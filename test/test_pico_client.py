"""Pico 端邏輯測試（不需要 Pico）：python -m unittest discover -s test -p "test_pico_client.py" """
import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "pico_epaper", "pico"))

import epaper_client as C  # noqa: E402

CFG = {"ssid": "s", "password": "wifi-secret", "host": "192.0.2.1", "port": 8095, "token": "token-secret"}
IMAGE = bytes(range(16)) * (C.SIZE // 16)
PanelError = type("PanelError", (Exception,), {})


class FakeSocket:
    """最多一次回傳 max_read bytes，模擬網路分段。"""

    def __init__(self, response, max_read=700):
        self.stream, self.max_read = io.BytesIO(response), max_read
        self.sent, self.closed = b"", False

    def write(self, data):
        self.sent += data

    def readline(self, size):
        return self.stream.readline(size)

    def readinto(self, buf):
        return self.stream.readinto(buf[:self.max_read])

    def close(self):
        self.closed = True


class FakeEPD:
    def __init__(self):
        self.log, self.data, self.refreshed = [], b"", False

    def begin(self):
        self.log.append("begin")

    def write(self, data):
        self.data += bytes(data)

    def refresh(self):
        self.log.append("refresh")

    def sleep(self):
        self.log.append("sleep")


def response(body=IMAGE, status=b"200 OK", length=None, digest=None):
    digest = hashlib.sha256(body).hexdigest() if digest is None else digest
    length = len(body) if length is None else length
    return (b"HTTP/1.0 " + status + b"\r\nServer: x\r\nContent-Length: " + str(length).encode()
            + b"\r\nX-SHA256: " + digest.encode() + b"\r\n\r\n" + body)


class DownloadTest(unittest.TestCase):
    def update(self, data):
        sock, epd = FakeSocket(data), FakeEPD()
        error = None
        try:
            with mock.patch("builtins.print"):
                C.update(CFG, epd, connect=lambda cfg: sock, wifi=False)
        except Exception as e:
            error = e
        self.assertTrue(sock.closed)
        self.assertEqual(epd.log[-1], "sleep")   # 不論成敗面板都要進入 sleep
        return epd, sock, error

    def test_success(self):
        epd, sock, error = self.update(response())
        self.assertIsNone(error)
        self.assertEqual(epd.log, ["begin", "refresh", "sleep"])
        self.assertEqual(epd.data, IMAGE)
        self.assertTrue(sock.sent.startswith(b"GET /epaper.bin HTTP/1.0\r\n"))
        self.assertIn(b"Authorization: Bearer token-secret\r\n", sock.sent)

    def test_failures_never_refresh_and_have_codes(self):
        cases = {
            "unauthorized": (response(b"", b"401 Unauthorized"), "server_auth"),
            "forbidden": (response(b"", b"403 Forbidden"), "server_auth"),
            "no image": (response(b"", b"503 Service Unavailable"), "server_no_image"),
            "server error": (response(b"", b"500 Oops"), "server_error"),
            "empty": (b"", "server_error"),
            "not http": (b"garbage", "server_error"),
            "wrong size": (response(IMAGE[:-2]), "download"),
            "truncated": (response()[:-100], "download"),
            "wrong hash": (response(digest="0" * 64), "download"),
            "no hash": (response(digest=""), "download"),
            "header flood": (b"HTTP/1.0 200 OK\r\n" + b"A: b\r\n" * 100 + b"\r\n", "download"),
        }
        for name, (data, code) in cases.items():
            with self.subTest(name):
                epd, _, error = self.update(data)
                self.assertIsNotNone(error)
                self.assertEqual(C.code_of(error), code)
                self.assertNotIn("refresh", epd.log)
                self.assertNotIn("secret", str(error))

    def test_other_codes(self):
        self.assertEqual(C.code_of(PanelError("BUSY timeout")), "panel")
        self.assertEqual(C.code_of(KeyError("x")), "unknown")

    def test_connect_failure_sleeps(self):
        epd = FakeEPD()
        with self.assertRaises(C.Trouble) as ctx:
            C.update(CFG, epd, connect=mock.Mock(side_effect=OSError("down")), wifi=False)
        self.assertEqual(ctx.exception.code, "server_down")
        self.assertEqual(epd.log, ["sleep"])


class WifiTest(unittest.TestCase):
    def error(self, status=1, connect_error=None):
        wlan = mock.Mock()
        wlan.status.return_value = status
        wlan.connect.side_effect = connect_error
        modules = {"network": mock.Mock(WLAN=lambda _: wlan), "rp2": mock.Mock()}
        with mock.patch.dict(sys.modules, modules), \
                mock.patch.object(C.time, "sleep_ms", create=True), \
                self.assertRaises(C.Trouble) as ctx:
            C.wifi_on(CFG)
        wlan.active.assert_called_with(False)   # 失敗後要關閉 Wi-Fi
        wlan.deinit.assert_called_once_with()   # 也要切斷無線晶片電源
        self.assertNotIn("secret", str(ctx.exception))
        return ctx.exception.code

    def test_power_off_can_be_disabled_and_old_firmware_is_ok(self):
        wlan = mock.Mock()
        with mock.patch("builtins.print"):
            C.wifi_off(wlan, {**CFG, "wifi_power_off": False})
            wlan.deinit.assert_not_called()
            wlan.deinit.side_effect = AttributeError("deinit")
            C.wifi_off(wlan, CFG)   # 沒有 deinit() 也不能拋出例外
        wlan.active.assert_called_with(False)


    def test_codes(self):
        self.assertEqual([self.error(st) for st in (-2, -3, 2, -1, 1, 0)],
                         ["wifi_not_found", "wifi_password", "wifi_no_ip"] + ["wifi_failed"] * 3)
        self.assertEqual(self.error(connect_error=OSError(1, "EPERM")), "wifi_chip")
        self.assertEqual(self.error(connect_error=OSError(5, "EIO")), "wifi_failed")


class ScreenTest(unittest.TestCase):
    # 開機圖全白；第 n 個問題的文字區填 n，方便確認取到正確的區塊
    FILE = b"\xff" * C.BASE + b"".join(bytes([n]) * C.STRIP for n in range(len(C.CODES)))

    def show(self, data, code):
        epd = FakeEPD()
        with tempfile.TemporaryDirectory() as d, mock.patch("builtins.print"):
            path = os.path.join(d, "screens.bin")
            if data is not None:
                with open(path, "wb") as f:
                    f.write(data)
            return C.show_screen(epd, code, path), epd

    def test_start(self):
        shown, epd = self.show(self.FILE, "start")
        self.assertTrue(shown)
        self.assertEqual(epd.data, b"\x11" * C.SIZE)
        self.assertEqual(epd.log, ["begin", "refresh", "sleep"])

    def test_error_replaces_only_title(self):
        shown, epd = self.show(self.FILE, C.CODES[5])   # 5 = 0b00000101
        self.assertTrue(shown)
        self.assertEqual(epd.data, b"\x00\x00\x01\x01" * C.STRIP + b"\x11" * ((C.BASE - C.STRIP) * 4))
        self.assertEqual(self.show(self.FILE, "no-such-code")[1].data,
                         self.show(self.FILE, "unknown")[1].data)

    def test_missing_or_bad_file_keeps_screen(self):
        for data in (None, b"", self.FILE[:-1], self.FILE + b"x"):
            shown, epd = self.show(data, "start")
            self.assertFalse(shown)
            self.assertEqual(epd.log, [])

    def test_when_to_show(self):
        self.assertTrue(C.need_screen("server_down", 1, False, "start", 0, 1))    # 開機圖 → 問題
        self.assertTrue(C.need_screen("server_down", 1, False, None, 0, 1))
        self.assertFalse(C.need_screen("server_down", 2, True, None, 0, 1))       # 短暫斷線保留資料
        self.assertTrue(C.need_screen("server_down", 3, True, None, 0, 1))
        self.assertFalse(C.need_screen("download", 9, True, "download", 0, C.REDRAW - 1))
        self.assertTrue(C.need_screen("download", 9, True, "download", 0, C.REDRAW))
        self.assertTrue(C.need_screen("wifi_failed", 9, True, "download", 0, 1))  # 問題改變
        self.assertFalse(C.need_screen("panel", 9, False, "start", 0, C.REDRAW))

    def test_reset_rules(self):
        self.assertEqual([C.need_reset(n, "wifi_chip") for n in (2, 3)], [False, True])
        self.assertEqual([C.need_reset(n, "wifi_not_found") for n in (11, 12)], [False, True])

    def test_quiet_boot_flag(self):
        machine = mock.Mock()
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(C, "QUIET_BOOT", os.path.join(d, "q")), \
                mock.patch.dict(sys.modules, {"machine": machine}):
            self.assertFalse(C.quiet_boot())
            C.auto_reset()
            self.assertEqual([C.quiet_boot(), C.quiet_boot()], [True, False])
        machine.reset.assert_called_once_with()


class RunLoopTest(unittest.TestCase):
    """模擬主迴圈；results 的每一項是一次更新的結果：True 成功、字串是問題代碼。"""

    class Stop(BaseException):
        pass

    def run_loop(self, results, quiet=False, config_error=None):
        events, now, last_refresh = [], [1000], [None]
        epd = FakeEPD()
        results = list(results)

        def refreshed():
            # 任兩次刷新至少間隔 180 秒
            if last_refresh[0] is not None:
                self.assertGreaterEqual(now[0] - last_refresh[0], 180)
            now[0] += 30
            last_refresh[0] = now[0]
            epd.refreshed = True

        def sleep(cfg, seconds):
            if not results:
                raise self.Stop
            now[0] += seconds

        def update(cfg, panel):
            result = results.pop(0)
            if result is True:
                refreshed()
                events.append("image")
                return
            events.append("fail")
            if result == "panel":
                refreshed()
                raise PanelError("BUSY timeout")
            raise C.Trouble(result)

        def show(panel, code):
            refreshed()
            events.append(code)
            return True

        def reset():
            events.append("reset")
            raise self.Stop

        load = mock.Mock(return_value=dict(CFG), side_effect=config_error)
        with mock.patch.dict(sys.modules, {"epd5in65f": mock.Mock(EPD=lambda: epd)}), \
                mock.patch.object(C, "load_config", load), \
                mock.patch.object(C, "quiet_boot", lambda: quiet), \
                mock.patch.object(C, "update", update), \
                mock.patch.object(C, "show_screen", show), \
                mock.patch.object(C, "auto_reset", reset), \
                mock.patch.object(C, "pause", sleep), \
                mock.patch.object(C.time, "time", lambda: now[0]), \
                mock.patch("builtins.print"):
            try:
                C.run()
            except self.Stop:
                pass
        return events

    def test_normal_boot(self):
        self.assertEqual(self.run_loop([True, True]), ["start", "image", "image"])

    def test_errors_then_connects(self):
        self.assertEqual(self.run_loop(["wifi_not_found", "wifi_not_found", "server_down", True]),
                         ["start", "fail", "wifi_not_found", "fail", "fail", "server_down", "image"])

    def test_outage_after_success(self):
        down = "server_down"
        self.assertEqual(self.run_loop([True, down, down, True, down, down, down, down, True]),
                         ["start", "image", "fail", "fail", "image",
                          "fail", "fail", "fail", down, "fail", "image"])

    def test_panel_error_is_not_followed_by_refresh(self):
        self.assertEqual(self.run_loop(["panel", "panel"]), ["start", "fail", "fail"])

    def test_automatic_reset(self):
        self.assertEqual(self.run_loop(["wifi_chip"] * 4),
                         ["start", "fail", "wifi_chip", "fail", "fail", "reset"])
        self.assertEqual(self.run_loop(["wifi_chip", True], quiet=True), ["fail", "wifi_chip", "image"])

    def test_bad_config(self):
        self.assertEqual(self.run_loop([], config_error=ValueError("missing config: token")), ["config"])


class PauseTest(unittest.TestCase):
    """用假時鐘測 pause()：lightsleep 可能提早或立刻返回。"""

    def pause(self, cfg, seconds, sleep_steps=()):
        now, calls = [0], []
        steps = list(sleep_steps)

        def lightsleep(ms):
            step = steps.pop(0) if steps else ms   # 實際睡了多久
            calls.append(("light", ms))
            now[0] += step

        def sleep_ms(ms):
            calls.append(("plain", ms))
            now[0] += ms

        fake_time = mock.Mock(ticks_ms=lambda: now[0], ticks_add=lambda a, b: a + b,
                              ticks_diff=lambda a, b: a - b, sleep_ms=sleep_ms)
        with mock.patch.dict(sys.modules, {"machine": mock.Mock(lightsleep=lightsleep)}), \
                mock.patch.object(C, "time", fake_time):
            C.pause(cfg, seconds)
        self.assertEqual(now[0], seconds * 1000)   # 不多不少
        return calls

    def test_light_sleep(self):
        self.assertEqual(self.pause(CFG, 150, []),
                         [("light", 60000), ("light", 60000), ("light", 30000)])

    def test_woken_early_continues(self):
        self.assertEqual(self.pause(CFG, 10, [4000]), [("light", 10000), ("light", 6000)])

    def test_returns_immediately_falls_back(self):
        calls = self.pause(CFG, 3, [0, 0, 0, 0])
        self.assertEqual(calls, [("light", 3000), ("plain", 1000), ("light", 2000), ("plain", 1000),
                                 ("light", 1000), ("plain", 1000)])

    def test_disabled(self):
        self.assertEqual(self.pause({**CFG, "light_sleep": False}, 2), [("plain", 1000)] * 2)


class ScheduleTest(unittest.TestCase):
    def test_never_shorter_than_panel_limit(self):
        self.assertEqual(C.next_wait({}, 0), 1800)
        self.assertEqual(C.next_wait({"interval_minutes": 1}, 0), 180)
        self.assertEqual([C.next_wait({}, n) for n in (1, 2, 3, 50)], [180, 300, 600, 600])
        self.assertGreaterEqual(min(C.RETRY), 180)
        self.assertGreaterEqual(C.MIN_WAIT, 180)

    def test_seconds_of_day_is_taipei_time(self):
        self.assertEqual(C.seconds_of_day(b"Wed, 02 Dec 2026 02:15:05 GMT"), 10 * 3600 + 15 * 60 + 5)
        self.assertEqual(C.seconds_of_day(b"Wed, 02 Dec 2026 23:00:00 GMT"), 7 * 3600)   # 跨日
        for bad in (b"", b"garbage", b"Wed, 02 Dec 2026 25:00:00 GMT", b"Wed, 02 Dec 2026 ab:00:00 GMT",
                    b"Wed, 02 Dec 2026 \xff:00:00 GMT"):
            self.assertIsNone(C.seconds_of_day(bad), bad)

    def aligned(self, cfg, clock_secs, elapsed_ms=0):
        fake = mock.Mock(ticks_ms=lambda: 5000 + elapsed_ms, ticks_diff=lambda a, b: a - b)
        with mock.patch.object(C, "time", fake):
            return C.aligned_wait(cfg, (clock_secs, 5000, None))

    def test_aligned_wait(self):
        def at(h, m, s=0):
            return h * 3600 + m * 60 + s

        # 間隔 30 分鐘：在 :00 與 :30 下載；刷新花的時間也要算進去
        self.assertEqual(self.aligned({}, at(10, 0, 5), 40000), 30 * 60 - 45)
        self.assertEqual(self.aligned({}, at(10, 17)), 13 * 60)
        # 離下一個時間點不到 3 分鐘（面板最短間隔）就等再下一個
        self.assertEqual(self.aligned({}, at(10, 28)), 32 * 60)
        self.assertEqual(self.aligned({"interval_minutes": 15}, at(10, 1)), 14 * 60)
        self.assertEqual(self.aligned({"interval_minutes": 120}, at(23, 0)), 3600)   # 偶數整點
        # 不對齊的情況：固定間隔
        self.assertEqual(self.aligned({"interval_minutes": 7}, at(10, 1)), 420)
        self.assertEqual(self.aligned({"align": False}, at(10, 17)), 1800)
        self.assertEqual(C.aligned_wait({}, None), 1800)

    def test_server_chooses_next_update(self):
        fake = mock.Mock(ticks_ms=lambda: 5000 + 40000, ticks_diff=lambda a, b: a - b)
        with mock.patch.object(C, "time", fake):
            # 主機說 1 小時後；下載和刷新花了 40 秒
            self.assertEqual(C.aligned_wait({}, (6 * 3600 + 8, 5000, 3600 - 8)), 3600 - 48)
            self.assertEqual(C.aligned_wait({}, (None, 5000, 3 * 3600)), 3 * 3600 - 40)   # 沒有 Date 也可以
            self.assertEqual(C.aligned_wait({}, (None, 5000, 200)), C.MIN_WAIT)           # 不短於面板限制
            self.assertEqual(C.aligned_wait({"align": False}, (None, 5000, 3 * 3600)), 1800)
            self.assertEqual(C.aligned_wait({}, (None, 5000, None)), 1800)
        for value, expected in ((b"3592", 3592), (b"86579", 86579), (b"0", None), (b"-5", None),
                                (b"172801", None), (b"", None), (b"abc", None), (b"\xff", None)):
            self.assertEqual(C.next_seconds(value), expected, value)

    def test_download_returns_server_clock(self):
        data = response().replace(b"Server: x\r\n", b"Server: x\r\nDate: Wed, 02 Dec 2026 02:15:05 GMT\r\n")
        with mock.patch.object(C.time, "ticks_ms", lambda: 123, create=True), mock.patch("builtins.print"):
            clock = C.update(CFG, FakeEPD(), connect=lambda cfg: FakeSocket(data), wifi=False)
        self.assertEqual(clock, (10 * 3600 + 15 * 60 + 5, 123, None))
        with mock.patch("builtins.print"):   # 沒有 Date 標頭
            self.assertIsNone(C.update(CFG, FakeEPD(), connect=lambda cfg: FakeSocket(response()), wifi=False))
        data = response().replace(b"Server: x\r\n", b"Server: x\r\nX-Next-Update: 3592\r\n")
        with mock.patch.object(C.time, "ticks_ms", lambda: 123, create=True), mock.patch("builtins.print"):
            clock = C.update(CFG, FakeEPD(), connect=lambda cfg: FakeSocket(data), wifi=False)
        self.assertEqual(clock, (None, 123, 3592))


class ConfigTest(unittest.TestCase):
    def load(self, cfg):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "c.json")
            with open(path, "w") as f:
                json.dump(cfg, f)
            return C.load_config(path)

    def test_config(self):
        self.assertEqual(self.load(CFG), CFG)
        for bad in ({"token": ""}, {"password": None}, {"token": "a\r\nX: y"}, {"host": "a\nb"}):
            with self.subTest(bad), self.assertRaises(ValueError) as ctx:
                self.load({**CFG, **bad})
            self.assertNotIn("secret", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
