"""電子紙測試：python -m unittest discover -s test -p "test_epaper.py"（在專案根目錄執行）"""
import hashlib
import ipaddress
import json
import os
import socket
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import date, datetime
from http.server import ThreadingHTTPServer
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from PIL import Image  # noqa: E402

from pico_epaper import agenda as A  # noqa: E402
from pico_epaper import gtasks as G  # noqa: E402
from pico_epaper import gtasks_auth as GA  # noqa: E402
from pico_epaper import render as R  # noqa: E402
from pico_epaper import server as S  # noqa: E402
from pico_epaper import today as T  # noqa: E402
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
        self.assertEqual(R.temp_axis([17, 29]), (16, 4))     # 不會變成 15~35
        self.assertEqual(R.temp_axis([13.8, 27]), (12, 4))
        self.assertEqual(R.temp_axis([20, 26]), (20, 2))
        self.assertEqual(R.temp_axis([-3, 2]), (-4, 2))
        self.assertEqual(R.temp_axis([3, 24]), (0, 6))
        self.assertEqual(R.temp_axis([-20, 50]), (-20, 20))
        with self.assertRaises(ValueError):
            R.temp_axis([-30, 60])
        self.assertEqual(R.hum_axis([61, 99]), (60, 10))
        self.assertEqual(R.hum_axis([59, 99]), (20, 20))
        self.assertEqual(R.hum_axis([5, 100]), (0, 25))

    @unittest.skipUnless(os.path.exists(R.DEFAULTS["font_file"]), "沒有字型檔")
    def test_render_all_states(self):
        many = [{"time": "09:00", "title": "很長的行程名稱" * 10, "ended": True}] * 6
        todo = [{"when": w, "title": "很長的待辦" * 10} for w in ("逾期", "今天", "", "", "")]
        agendas = (None,
                   {"events": [], "calendar": "ok", "todos": [], "todo_error": ""},
                   {"events": many, "calendar": "ok", "todos": todo, "todo_error": "Google 授權已失效"},
                   {"events": many[:2], "calendar": "error", "todos": [], "todo_error": "待辦檔讀取失敗"})
        for agenda in agendas:
            with self.subTest(agenda=agenda):
                data = {**sample(), "agenda": agenda}
                self.assertEqual(len(R.pack(R.render(data))), 134400)

    def test_agenda_rows(self):
        r = R.Renderer({**sample(), "agenda": {
            "events": [{"time": "09:00", "title": "早會", "ended": True}, {"time": "14:00", "title": "牙醫", "ended": False}],
            "calendar": "ok", "todo_error": "",
            "todos": [{"when": "", "title": "買牛奶"}, {"when": "逾期", "title": "繳費"}]}})
        rows, message = r.agenda_rows()
        self.assertEqual([(w, t) for w, t, _ in rows], [("14:00", "牙醫"), ("逾期", "繳費"), ("□", "買牛奶")])
        self.assertEqual(message, "")
        r = R.Renderer({**sample(), "agenda": {"events": [], "calendar": "off", "todos": [], "todo_error": ""}})
        self.assertEqual(r.agenda_rows(), ([(None, "今天沒有行程和待辦", R.BLACK)], "未設定行事曆"))

    def test_upcoming(self):
        data = sample()
        data["now"] = 37.5   # 今天 13:30
        data["hourly"] = [{"x": x, "temp": 20 + (x % 24) / 4, "hum": 80} for x in range(36, 70)]
        lo, hi, marks = R.Renderer(data).upcoming()
        self.assertEqual((lo, hi), (20.0, 25.75))   # 37～61 時：13 時～隔天 13 時
        self.assertEqual([h for h, _ in marks], [15, 18, 21, 0, 3, 6, 9, 12])
        data["hourly"] = []
        self.assertIsNone(R.Renderer(data).upcoming())

    def air_texts(self, air, indoor=True):
        r = R.Renderer({**sample(), "air": air})
        with mock.patch.object(r, "text") as text:
            r.air(0, indoor)
        return [(c.args[0], c.args[2]) for c in text.call_args_list]

    def test_air(self):
        def v(value):
            return {"value": value, "time": "17:00"}

        self.assertEqual(self.air_texts({"co2": v(565), "pm25_in": v(1)}),
                         [("CO2 565 ppm", R.BLACK), ("PM2.5 1 µg/m³", R.BLACK)])
        self.assertEqual(self.air_texts(None), [("CO2 —", R.BLACK), ("PM2.5 —", R.BLACK)])
        self.assertEqual(self.air_texts({"co2": v(1000), "pm25_out": v(10), "pm25_in": v(35)}),
                         [("CO2 1000 請開窗", R.RED), ("PM2.5 35 µg/m³", R.RED)])
        # 室外 PM2.5 太高或沒有資料時，不建議開窗
        for outside in (v(50), None):
            self.assertEqual(self.air_texts({"co2": v(1200), "pm25_out": outside})[0], ("CO2 1200 偏高", R.RED))
        self.assertEqual(self.air_texts({"pm25_out": v(16)}, False), [("PM2.5 16 µg/m³（17:00）", R.BLACK)])

    def range_texts(self, outdoor):
        outdoor = {"label": "室外", "time": "09:50", "temp": 21.4, "hum": 70.0,
                   "tmin": 17.1, "tmax": 21.4, "hmin": 65.0, "hmax": 90.0, **outdoor}
        data = sample()
        data["panels"] = [data["panels"][0], outdoor]
        r = R.Renderer(data)
        with mock.patch.object(r, "text") as text, mock.patch.object(r, "air"):
            r.current()
        return [c.args[0] for c in text.call_args_list if c.args[1] == 15]

    def test_temperature_ranges(self):
        # 室內是今天的實測範圍；室外溫溼度都是今天的預報範圍（JSON 會把 tuple 變成 list）
        self.assertEqual(self.range_texts({"forecast": {"temp": [18.0, 27.0], "hum": [61.0, 95.0]}}),
                         ["22.2~23.6", "62~76", "預報 18~27", "61~95"])
        self.assertEqual(self.range_texts({"forecast": {"temp": None, "hum": None}})[2:], ["預報 —", "—"])

    def test_just_after_midnight(self):
        # 室內目前值是昨天的最後一筆、今天還沒有實測：範圍顯示「—」
        data = sample()
        data["panels"][0].update(tmin=None, tmax=None, hmin=None, hmax=None)
        r = R.Renderer(data)
        with mock.patch.object(r, "text") as text, mock.patch.object(r, "air"):
            r.current()
        texts = [c.args[0] for c in text.call_args_list]
        # 室內今天的範圍與室外（這份資料沒有預報）的範圍都是「—」
        self.assertEqual([t for t, c in zip(texts, text.call_args_list) if c.args[1] == 15], ["—"] * 4)
        self.assertIn("沒有最近的資料", texts)   # 室外沒有觀測

        # 室外沒有觀測時，未來 24 小時的預報範圍照樣顯示
        self.assertEqual(self.range_texts({"time": None, "forecast": {"temp": [19.0, 30.0], "hum": [61.0, 88.0]}})[2:],
                         ["預報 19~30", "61~88"])


class RenderScheduleTest(unittest.TestCase):
    def test_renders_two_minutes_before_aligned_times(self):
        def at(h, m, s=0):
            return 20 * 86400 + h * 3600 + m * 60 + s

        self.assertEqual(S.next_render_delay(10, at(9, 58, 5)), 600 - 5)    # :58:05 → :08
        self.assertEqual(S.next_render_delay(10, at(10, 0, 31)), 7 * 60 + 29)   # 剛啟動 → :08
        self.assertEqual(S.next_render_delay(10, at(10, 7, 30)), 30 + 600)   # 不到 60 秒就跳過
        self.assertEqual(S.next_render_delay(7, at(10, 0)), 420)             # 不能整除一天：固定間隔


class ForecastRangeTest(unittest.TestCase):
    def rows(self, day, hour_temps):
        return [(datetime(2026, 12, day, h), None, {"Temperature": str(t)}) for h, t in hour_temps]

    def test_next_24_hours(self):
        t = "Temperature"
        now = datetime(2026, 12, 2, 23, 23)
        rows = (self.rows(2, [(22, 30), (23, 20)])             # 22 時已經過去；23 時是目前這個小時，要算
                + self.rows(3, [(5, 14), (9, "-"), (13, 22), (23, 18)])
                + self.rows(4, [(0, 5)]))                      # 超過 24 小時
        self.assertEqual(T.forecast_range(rows, now, t), (14.0, 22.0))
        hum = [(datetime(2026, 12, 3, 6), None, {"RelativeHumidity": "95"}),
               (datetime(2026, 12, 3, 14), None, {"RelativeHumidity": "61"})]
        self.assertEqual(T.forecast_range(hum, now, "RelativeHumidity"), (61.0, 95.0))
        self.assertIsNone(T.forecast_range([], now, t))
        self.assertIsNone(T.forecast_range(self.rows(2, [(10, 25)]), now, t))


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


class FakeResponse:
    def __init__(self, data, status=200):
        self.data, self.status_code = data, status

    def json(self):
        return self.data


class GoogleTasksTest(unittest.TestCase):
    today = date(2026, 12, 1)
    cred = {"client_id": "id", "client_secret": "SECRET-client", "refresh_token": "SECRET-refresh"}

    def load(self, get=None, post=None):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(G, "logger") as log, \
                mock.patch.object(G.requests, "get", side_effect=get) as self.get, \
                mock.patch.object(G.requests, "post", side_effect=post):
            path = os.path.join(d, "t.json")
            with open(path, "w") as f:
                json.dump(self.cred, f)
            result = G.load(path, self.today)
        self.assertNotIn("SECRET", str(log.mock_calls))
        return result

    def test_select(self):
        tasks = [
            {"title": "沒日期 1"}, {"title": "未來", "due": "2026-12-02T00:00:00.000Z"},
            {"title": "今天", "due": "2026-12-01T00:00:00.000Z"},
            {"title": "逾期新", "due": "2026-11-30T00:00:00.000Z"},
            {"title": "逾期舊", "due": "2026-10-01T00:00:00.000Z"},
            {"title": "完成", "status": "completed"}, {"title": "刪除", "deleted": True},
            {"title": " "}, {"title": "沒日期 2"},
        ]
        self.assertEqual([(t["when"], t["title"]) for t in G.select(tasks, self.today)],
                         [("逾期", "逾期舊"), ("逾期", "逾期新"), ("今天", "今天"),
                          ("", "沒日期 1"), ("", "沒日期 2")])

    def test_load_all_lists_and_pages(self):
        pages = [FakeResponse({"items": [{"id": "a/b"}, {"id": "c"}]}),
                 FakeResponse({"items": [{"title": "1"}], "nextPageToken": "p2"}),
                 FakeResponse({"items": [{"title": "2"}]}), FakeResponse({})]
        todos, status = self.load(pages, [FakeResponse({"access_token": "SECRET-access"})])
        self.assertEqual(([t["title"] for t in todos], status), (["1", "2"], "ok"))
        self.assertEqual(self.get.call_args_list[1].args[0], G.API + "lists/a%2Fb/tasks")
        for call in self.get.call_args_list:
            self.assertFalse(call.kwargs["allow_redirects"])

    def test_failures(self):
        ok = [FakeResponse({"access_token": "SECRET-access"})]
        self.assertEqual(self.load(post=[FakeResponse({"error": "invalid_grant"}, 400)]), ([], "expired"))
        self.assertEqual(self.load(post=[FakeResponse({"error": "invalid_client"}, 401)]), ([], "error"))
        self.assertEqual(self.load(post=G.requests.ConnectionError("SECRET")), ([], "error"))
        self.assertEqual(self.load([FakeResponse({"error": "SECRET"}, 403)], ok), ([], "error"))
        # 任何一個清單失敗就整個算失敗，不顯示不完整的內容
        self.assertEqual(self.load([FakeResponse({"items": [{"id": "a"}, {"id": "b"}]}),
                                    FakeResponse({"items": [{"title": "1"}]}), FakeResponse({}, 500)], ok),
                         ([], "error"))
        self.assertEqual(G.load("no/such/file.json", self.today), ([], "off"))

    def test_merge_with_file(self):
        tasks = [{"when": "今天", "title": "回信 📧"}]
        for status, from_file, expected in (
                ("ok", ["買牛奶"], (2, "")), ("off", [], (1, "")),
                ("expired", ["買牛奶"], (2, "Google 授權已失效")),
                ("error", None, (1, "Google Tasks 讀取失敗")), ("ok", None, (1, "待辦檔讀取失敗"))):
            with mock.patch.object(A.gtasks, "load", return_value=(tasks, status)), \
                    mock.patch.object(A, "load_todos", return_value=from_file):
                todos, error = A.collect_todos({}, self.today)
            self.assertEqual((len(todos), error), expected)
            self.assertEqual(todos[0], {"when": "今天", "title": "回信"})


class GoogleAuthTest(unittest.TestCase):
    client = {"client_id": "id", "client_secret": "s"}

    def test_client_json(self):
        self.assertEqual(GA.read_client(json.dumps({"installed": {**self.client, "x": 1}})), self.client)
        for bad in ("", "[]", "{}", json.dumps({"web": self.client})):
            with self.subTest(bad), self.assertRaises(GA.SetupError):
                GA.read_client(bad)

    def callback(self, queries):
        """依序送出瀏覽器請求，回傳 (授權碼或例外, 各請求的狀態碼)。"""
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        statuses = []

        def browser():
            for q in queries:
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}{q}", timeout=5) as r:
                        statuses.append(r.status)
                except urllib.error.HTTPError as e:
                    with e:
                        statuses.append(e.code)

        thread = threading.Thread(target=browser, daemon=True)
        try:
            result = GA.wait_for_code(port, "good", thread.start, wait_seconds=10)
        except GA.SetupError as e:
            result = e
        thread.join(5)
        return result, statuses

    def test_callback_requires_state(self):
        self.assertEqual(self.callback(["/favicon.ico", "/?code=evil", "/?code=evil&state=bad",
                                        "/x?code=evil&state=good", "/?code=real&state=good"]),
                         ("real", [400, 400, 400, 400, 200]))

    def test_callback_denied(self):
        result, _ = self.callback(["/?error=access_denied&state=good"])
        self.assertIsInstance(result, GA.SetupError)

    def test_exchange_checks_scope_and_refresh_token(self):
        good = {"scope": "openid " + G.SCOPE, "refresh_token": "r"}
        cases = ((good, 200, True), ({**good, "scope": "openid"}, 200, False),
                 ({"scope": G.SCOPE}, 200, False), ({"error": "x"}, 400, False))
        for data, status, ok in cases:
            with self.subTest(data=data), \
                    mock.patch.object(GA.requests, "post", return_value=FakeResponse(data, status)) as post:
                if ok:
                    self.assertEqual(GA.exchange(self.client, "c", "v", "http://127.0.0.1:1"),
                                     {**self.client, "refresh_token": "r"})
                    self.assertEqual(post.call_args.kwargs["data"]["code_verifier"], "v")
                else:
                    with self.assertRaises(GA.SetupError):
                        GA.exchange(self.client, "c", "v", "http://127.0.0.1:1")

    @unittest.skipIf(os.name == "nt", "Windows 沒有 POSIX 檔案權限")
    def test_saved_file_is_private(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "t.json")
            GA.save(path, {"refresh_token": "1"})
            GA.save(path, {"refresh_token": "2"})
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
            self.assertEqual(os.listdir(d), ["t.json"])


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
                    {"token": "REPLACE_ME"}, {"token": ""}, {"update_hours": []}, {"update_hours": [24]},
                    {"update_hours": [6, 6]}, {"update_hours": "6"}, {"update_hours": [6.5]}, {"update_hours": [True]}):
            with self.subTest(bad), self.assertRaises(ValueError):
                S.check_config({**CONFIG, **bad})
        self.assertEqual(S.check_config({**CONFIG, "update_hours": [21, 0, 6]})["update_hours"], [0, 6, 21])

    def test_next_update_seconds(self):
        hours = [0, 3, 6, 7, 8, 9, 12, 15, 18, 21]

        def at(h, m, s=0):
            return 1_800_000_000 - 1_800_000_000 % 86400 + h * 3600 + m * 60 + s

        self.assertEqual(S.next_update_seconds(hours, at(6, 0, 8)), 3600 - 8)      # 06:00 下載 → 07:00
        self.assertEqual(S.next_update_seconds(hours, at(9, 0, 5)), 3 * 3600 - 5)  # 09:00 → 12:00
        self.assertEqual(S.next_update_seconds(hours, at(21, 0, 3)), 3 * 3600 - 3) # 跨日到 00:00
        self.assertEqual(S.next_update_seconds(hours, at(4, 10)), 110 * 60)        # 重開機後 → 06:00
        self.assertEqual(S.next_update_seconds(hours, at(6, 58)), 3600 + 120)      # 不到 3 分鐘 → 07:00
        self.assertEqual(S.next_update_seconds([8], at(8, 0, 10)), 86400 - 10)     # 一天只更新一次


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
        self.assertTrue(headers["Date"].endswith(" GMT"))   # Pico 用它對時
        self.assertIsNone(headers["X-Next-Update"])          # 沒設定 update_hours 就不給
        self.cfg["update_hours"] = [0, 3, 6, 7, 8, 9, 12, 15, 18, 21]
        next_update = int(self.get()[2]["X-Next-Update"])
        self.assertTrue(S.NEXT_MIN_SECONDS <= next_update <= 6 * 3600, next_update)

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
