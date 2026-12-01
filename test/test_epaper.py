"""電子紙測試：python -m unittest discover -s test -p "test_epaper.py"（在專案根目錄執行）"""
import hashlib
import ipaddress
import os
import sys
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime
from http.server import ThreadingHTTPServer
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from PIL import Image  # noqa: E402

from pico_epaper import agenda as A  # noqa: E402
from pico_epaper import render as R  # noqa: E402
from pico_epaper import server as S  # noqa: E402
from pico_epaper import waiting_image as WI  # noqa: E402

TOKEN = "t" * 40
CONFIG = {"host": "127.0.0.1", "allowed_network": "127.0.0.0/8", "token": TOKEN}


def sample():
    def fc(rain, pop=None, until=None):
        return {"kind": "forecast", "rain": rain, "pop": pop, "until": until}

    days = [{"kind": "observed", "mm": 120}, {"kind": "observed", "mm": 2.5},
            fc(True, 80), {"kind": "none"}, fc(False, None, "06")]
    return {
        "date": "2026-12-01", "now": 37.5,
        "panels": [
            {"label": "室內", "time": "13:14", "temp": 22.7, "hum": 69.1,
             "tmin": 22.2, "tmax": 23.6, "hmin": 61.6, "hmax": 76.0},
            {"label": "室外", "time": None},
        ],
        # 中間缺 10 小時：應該斷開而不是出錯
        "observed": [{"x": x, "temp": 15 + x / 5, "hum": 90 - x} for x in (0, 1, 2, 12, 13)],
        "hourly": [{"x": x, "temp": 20, "hum": 80} for x in (38, 39, 40)],
        "blocks": [{"x0": 40, "x1": 52, "temp": 25, "hum": 100}],
        "days": [{"date": f"2026-{m:02d}-{d:02d}", **v}
                 for (m, d), v in zip(((11, 30), (12, 1), (12, 2), (12, 3), (12, 4)), days)],
    }


class RenderTest(unittest.TestCase):
    def test_rain_levels(self):
        self.assertEqual([R.rain_length(mm, 10, 80) for mm in (0.1, 9.9, 10, 79.9, 80)], [8, 8, 16, 16, 26])

    def test_pack_order(self):
        img = Image.new("P", (R.W, R.H), R.WHITE)
        img.putpixel((0, 0), R.RED)
        img.putpixel((1, 0), R.BLUE)
        body = R.pack(img)
        self.assertEqual(len(body), 134400)
        self.assertEqual(body[:2], bytes([0x43, 0x11]))

    def test_pack_rejects_unknown_color(self):
        img = Image.new("P", (R.W, R.H), R.WHITE)
        img.putpixel((5, 5), 7)
        with self.assertRaises(ValueError):
            R.pack(img)

    def test_axes(self):
        self.assertEqual(R.temp_axis([13.8, 27]), (10, 5))
        self.assertEqual(R.temp_axis([-3, 2]), (-5, 5))
        self.assertEqual(R.temp_axis([3, 24]), (0, 10))
        self.assertEqual(R.hum_axis([61, 99]), (60, 10))
        self.assertEqual(R.hum_axis([59, 99]), (20, 20))
        self.assertEqual(R.hum_axis([5, 100]), (0, 25))

    @unittest.skipUnless(os.path.exists(R.DEFAULTS["font_file"]), "沒有字型檔")
    def test_render_all_states(self):
        many = [{"time": "09:00", "title": "很長的行程名稱" * 10, "ended": True}] * 6
        for agenda in (None,
                       {"events": [], "calendar": "ok", "todos": []},
                       {"events": many, "calendar": "ok", "todos": ["待辦"] * 9},
                       {"events": many[:2], "calendar": "error", "todos": None}):
            with self.subTest(agenda=agenda):
                data = {**sample(), "agenda": agenda}
                self.assertEqual(len(R.pack(R.render(data))), 134400)


ICS = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//test//
BEGIN:VEVENT
UID:weekly
DTSTART;TZID=Asia/Taipei:20261103T100000
DTEND;TZID=Asia/Taipei:20261103T110000
RRULE:FREQ=WEEKLY
SUMMARY:每週會議 🎉
END:VEVENT
BEGIN:VEVENT
UID:utc
DTSTART:20261201T060000Z
DTEND:20261201T070000Z
SUMMARY:UTC 下午兩點
END:VEVENT
BEGIN:VEVENT
UID:allday
DTSTART;VALUE=DATE:20261201
DTEND;VALUE=DATE:20261202
SUMMARY:全天活動
END:VEVENT
BEGIN:VEVENT
UID:overnight
DTSTART;TZID=Asia/Taipei:20261130T220000
DTEND;TZID=Asia/Taipei:20261201T013000
SUMMARY:跨夜
END:VEVENT
BEGIN:VEVENT
UID:cancelled
DTSTART;TZID=Asia/Taipei:20261201T120000
DTEND;TZID=Asia/Taipei:20261201T130000
STATUS:CANCELLED
SUMMARY:已取消
END:VEVENT
BEGIN:VEVENT
UID:yesterday
DTSTART;VALUE=DATE:20261130
DTEND;VALUE=DATE:20261201
SUMMARY:昨天全天
END:VEVENT
BEGIN:VEVENT
UID:tomorrow
DTSTART;TZID=Asia/Taipei:20261202T000000
DTEND;TZID=Asia/Taipei:20261202T010000
SUMMARY:明天零點
END:VEVENT
END:VCALENDAR
""".replace("\n", "\r\n").encode()
SECRET_URL = "https://calendar.example/private-SECRET/basic.ics"


class AgendaTest(unittest.TestCase):
    now = datetime(2026, 12, 1, 12, 0, tzinfo=A.TZ)

    def test_events_today(self):
        self.assertEqual(A.parse_events(ICS, self.now), [
            {"time": "全天", "title": "全天活動", "ended": False},
            {"time": "~01:30", "title": "跨夜", "ended": True},
            {"time": "10:00", "title": "每週會議", "ended": True},
            {"time": "14:00", "title": "UTC 下午兩點", "ended": False},
        ])

    def test_todos(self):
        text = "# 註解\n\n買牛奶\n- [ ] 繳電費\n[x] 完成\n* [X] 也完成\n- 回信 📧\n"
        self.assertEqual(A.parse_todos(text), ["買牛奶", "繳電費", "回信"])

    def test_missing_todo_file_is_empty(self):
        self.assertEqual(A.load_todos("no/such/file.txt"), [])

    def test_calendar_states(self):
        self.assertEqual(A.load_events([], self.now), ([], "off"))
        with mock.patch.object(A, "download", return_value=ICS):
            events, status = A.load_events([SECRET_URL], self.now)
        self.assertEqual((len(events), status), (4, "ok"))

    def test_failure_is_reported_without_leaking_url(self):
        with mock.patch.object(A, "logger") as log, \
                mock.patch.object(A.requests, "get", side_effect=A.requests.ConnectionError(SECRET_URL)):
            self.assertEqual(A.load_events([SECRET_URL], self.now), ([], "error"))
        self.assertTrue(log.error.called)
        self.assertNotIn("SECRET", str(log.mock_calls))

    def test_download_rejects_http_and_redirects(self):
        with mock.patch.object(A.requests, "get") as get:
            for url in ("http://calendar.example/x.ics", "file:///etc/passwd"):
                with self.subTest(url), self.assertRaises(ValueError):
                    A.download(url)
            get.assert_not_called()
            get.return_value.__enter__.return_value.status_code = 302
            with self.assertRaises(ValueError):
                A.download("webcal://calendar.example/x.ics")
            self.assertEqual(get.call_args.args[0], "https://calendar.example/x.ics")
            self.assertFalse(get.call_args.kwargs["allow_redirects"])


class ScreensTest(unittest.TestCase):
    def test_messages_match_pico_codes(self):
        pico = os.path.join(os.path.dirname(__file__), "..", "pico_epaper", "pico")
        with mock.patch.object(sys, "path", [pico] + sys.path):
            import epaper_client
        self.assertEqual(tuple(WI.MESSAGES), epaper_client.CODES)
        self.assertEqual(WI.STRIP_ROWS * epaper_client.LINE, epaper_client.STRIP)

    def test_one_bit_order(self):
        img = Image.new("P", (16, 1), R.WHITE)
        img.putpixel((0, 0), R.BLACK)
        img.putpixel((15, 0), R.BLACK)
        self.assertEqual(WI.one_bit(img), bytes([0x7F, 0xFE]))
        img.putpixel((3, 0), R.RED)
        with self.assertRaises(ValueError):
            WI.one_bit(img)


class ConfigTest(unittest.TestCase):
    def test_rejects_unsafe_config(self):
        for bad in ({"host": "0.0.0.0"}, {"host": "::"}, {"allowed_network": "8.8.8.0/24"},
                    {"token": "REPLACE_ME"}, {"token": ""}):
            with self.subTest(bad), self.assertRaises(ValueError):
                S.check_config({**CONFIG, **bad})


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.cfg = S.check_config(CONFIG)
        self.store = S.ImageStore(60)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), S.make_handler(self.cfg, self.store))
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        patcher = mock.patch.object(S, "logger")
        self.logger = patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def get(self, path=S.PATH, token=TOKEN, method="GET"):
        req = urllib.request.Request(f"http://127.0.0.1:{self.httpd.server_port}{path}", method=method)
        if token is not None:
            req.add_header("Authorization", "Bearer " + token)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, r.read(), r.headers
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read(), e.headers

    def test_download(self):
        self.store.set(b"\x11" * 134400)
        status, body, headers = self.get()
        self.assertEqual((status, len(body)), (200, 134400))
        self.assertEqual(headers["X-SHA256"], hashlib.sha256(body).hexdigest())

    def test_requires_token(self):
        self.store.set(b"secret")
        for token in (None, "", "x" * 40, TOKEN + "x"):
            with self.subTest(token=token):
                self.assertEqual(self.get(token=token)[:2], (401, b""))

    def test_rejects_other_network(self):
        self.store.set(b"secret")
        self.cfg["allowed_network"] = ipaddress.ip_network("192.168.31.0/24")
        self.assertEqual(self.get()[:2], (403, b""))

    def test_only_image_path_and_get(self):
        self.store.set(b"x")
        for path in ("/", "/setting/AQDC-home.json", "/epaper.bin/../common.py"):
            self.assertEqual(self.get(path)[0], 404)
        self.assertEqual(self.get(method="POST")[0], 501)

    def test_no_image_or_stale_returns_503(self):
        self.assertEqual(self.get()[0], 503)
        self.store.set(b"x")
        self.store.max_age = -1
        self.assertEqual(self.get()[0], 503)

    def test_token_not_logged(self):
        self.get()
        self.get(token="wrong-token-value")
        logged = str(self.logger.mock_calls)
        self.assertIn(S.PATH, logged)
        self.assertNotIn(TOKEN, logged)
        self.assertNotIn("wrong-token-value", logged)

    def test_failure_keeps_previous_image(self):
        self.store.set(b"old")
        with mock.patch.object(S, "collect", side_effect=RuntimeError("password=hunter2")):
            self.assertFalse(S.render_once(self.cfg, self.store))
        self.assertEqual(self.store.get()[0], b"old")
        self.assertNotIn("hunter2", str(self.logger.mock_calls))


if __name__ == "__main__":
    unittest.main()
