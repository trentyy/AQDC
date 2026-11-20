"""純邏輯單元測試：python -m unittest discover -s test -p "test_logic.py"（在專案根目錄執行）"""
import os
import sys
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from actor_logic import PresenceDetector, auto_control_active, is_in_time_range, pick_state, plan_commands, switch_change_reason  # noqa: E402
from sensor_parse import parse_payload  # noqa: E402


def h(hours, minutes=0):
    return timedelta(hours=hours, minutes=minutes)


class TimeRangeTest(unittest.TestCase):
    def test_boundaries(self):
        self.assertTrue(is_in_time_range(h(8), h(8), h(18)))    # 起點含
        self.assertFalse(is_in_time_range(h(18), h(8), h(18)))  # 終點不含
        self.assertTrue(is_in_time_range(h(0), h(0), h(6)))     # 00:00 不再漏掉

    def test_overnight(self):
        self.assertTrue(is_in_time_range(h(23), h(22), h(6)))
        self.assertTrue(is_in_time_range(h(3), h(22), h(6)))
        self.assertFalse(is_in_time_range(h(12), h(22), h(6)))

    def test_empty_range(self):
        self.assertFalse(is_in_time_range(h(8), h(8), h(8)))


class PickStateTest(unittest.TestCase):
    states = [  # 與資料庫一樣以 state DESC 排列
        {"state": 2, "in_home": 0, "start_time": h(0), "end_time": h(24)},
        {"state": 1, "in_home": 1, "start_time": h(8), "end_time": h(22)},
    ]

    def test_match(self):
        self.assertEqual(pick_state(self.states, h(10), True)["state"], 1)
        self.assertEqual(pick_state(self.states, h(10), False)["state"], 2)

    def test_fallback_is_lowest_state(self):
        self.assertEqual(pick_state(self.states, h(23), True)["state"], 1)

    def test_empty(self):
        with self.assertRaises(ValueError):
            pick_state([], h(10), True)


class PresenceTest(unittest.TestCase):
    now = datetime(2025, 1, 1, 12, 0)

    def samples(self, co2, minutes_ago=0, n=5):
        return [(self.now - timedelta(minutes=minutes_ago + i), co2) for i in range(n)]

    def test_enter_home(self):
        p = PresenceDetector(initial=False)
        self.assertTrue(p.update(self.samples(700), self.now))

    def test_hysteresis_keeps_state(self):
        p = PresenceDetector(initial=True)
        self.assertTrue(p.update(self.samples(550), self.now))   # 500~600 之間不變
        p = PresenceDetector(initial=False)
        self.assertFalse(p.update(self.samples(550), self.now))

    def test_leave_needs_delay(self):
        p = PresenceDetector(initial=True, away_minutes=30)
        self.assertTrue(p.update(self.samples(450), self.now))
        later = self.now + timedelta(minutes=31)
        self.assertFalse(p.update([(later - timedelta(minutes=i), 450) for i in range(5)], later))

    def test_rise_resets_away_timer(self):
        p = PresenceDetector(initial=True, away_minutes=30)
        p.update(self.samples(450), self.now)
        mid = self.now + timedelta(minutes=20)
        p.update([(mid - timedelta(minutes=i), 700) for i in range(5)], mid)
        end = self.now + timedelta(minutes=35)
        self.assertTrue(p.update([(end - timedelta(minutes=i), 450) for i in range(5)], end))

    def test_stale_keeps_state(self):
        p = PresenceDetector(initial=True)
        self.assertTrue(p.update(self.samples(400, minutes_ago=60), self.now))
        self.assertTrue(p.stale)
        self.assertTrue(p.update([], self.now))

    def test_invalid_values_ignored(self):
        p = PresenceDetector(initial=True)
        p.update([(self.now, 0), (self.now, None)], self.now)
        self.assertTrue(p.stale)


class ParsePayloadTest(unittest.TestCase):
    good = {
        "DS18B20": {"Temperature": 25.1},
        "DHT22": {"Temperature": 25.0, "Humidity": 60.5},
        "PMS7003": {"PM1": 3, "PM2_5": 5, "PM10": 6},
        "MHZ19B": {"CO2": 620, "Temperature": 26},
    }

    def test_all_good(self):
        rows, rejected = parse_payload(self.good)
        self.assertEqual(len(rows), 4)
        self.assertEqual(rejected, [])

    def test_null_and_out_of_range(self):
        bad = dict(self.good)
        bad["DS18B20"] = {"Temperature": -127}
        bad["DHT22"] = {"Temperature": None, "Humidity": 60}
        bad["MHZ19B"] = {"CO2": 0, "Temperature": 26}
        rows, rejected = parse_payload(bad)
        self.assertEqual([r[0] for r in rows], ["home_pms7003"])
        self.assertEqual(len(rejected), 3)

    def test_missing_block(self):
        rows, rejected = parse_payload({})
        self.assertEqual(rows, [])
        self.assertEqual(len(rejected), 4)


class WebParseTest(unittest.TestCase):
    cwa = {"records": {"Station": [{
        "StationName": "新竹", "StationId": "467571",
        "ObsTime": {"DateTime": "2026-11-20T16:50:00+08:00"},
        "WeatherElement": {"AirTemperature": "16.3", "RelativeHumidity": "56",
                           "AirPressure": "1020.8", "Now": {"Precipitation": "0.0"}}}]}}

    def test_cwa_ok(self):
        from web_parse import parse_cwa
        d = parse_cwa(self.cwa)
        self.assertEqual(d["StationName"], "新竹")
        self.assertEqual(d["AirTemperature"], "16.3")
        self.assertEqual(d["AirPressure"], "1020.8")
        self.assertNotIn("Now", d)

    def test_cwa_missing(self):
        from web_parse import parse_cwa
        import copy
        j = copy.deepcopy(self.cwa)
        j["records"]["Station"][0]["WeatherElement"]["AirTemperature"] = "-99"
        self.assertIsNone(parse_cwa(j))
        j = copy.deepcopy(self.cwa)
        j["records"]["Station"][0]["WeatherElement"]["AirPressure"] = "-99"
        self.assertNotIn("AirPressure", parse_cwa(j))
        self.assertIsNone(parse_cwa({"records": {"Station": []}}))

    def test_cwa_station_id_filter(self):
        from web_parse import parse_cwa
        self.assertIsNotNone(parse_cwa(self.cwa, station_id="467571"))
        self.assertIsNone(parse_cwa(self.cwa, station_id="C0D660"))   # API 回了別的測站

    def test_cwa_stations_setting(self):
        from common import cwa_stations
        legacy = {"cwa": {"params": {"StationId": "467571"}}}
        self.assertEqual(cwa_stations(legacy),
                         [{"id": "467571", "label": "default", "table": "cwa_Home"}])
        new = {"cwa": {"params": {}, "stations": [
            {"id": "CAD090", "label": "home", "table": "cwa_Home"},
            {"id": "C0D660", "label": "work", "table": "cwa_Work"}]}}
        self.assertEqual([s["table"] for s in cwa_stations(new)], ["cwa_Home", "cwa_Work"])

    epa = [
        {"itemengname": "PM10", "monitordate": "2026-11-20 14:00", "concentration": "30"},
        {"itemengname": "PM2.5", "monitordate": "2026-11-20 15:00", "concentration": "11"},
        {"itemengname": "PM10", "monitordate": "2026-11-20 15:00", "concentration": "34"},
        {"itemengname": "O3", "monitordate": "2026-11-20 15:00", "concentration": "41"},
    ]

    def test_epa_list_and_dict(self):
        from web_parse import parse_epa
        for payload in (self.epa, {"records": self.epa}):
            d = parse_epa(payload)
            self.assertEqual(d["PM2_5"], "11")
            self.assertEqual(d["PM10"], "34")
            self.assertEqual(d["time"], datetime(2026, 11, 20, 15, 0))

    def test_epa_empty_or_blank(self):
        from web_parse import parse_epa
        self.assertIsNone(parse_epa([]))
        self.assertIsNone(parse_epa({"records": []}))
        self.assertIsNone(parse_epa([{"itemengname": "PM10", "monitordate": "2026-11-20 15:00",
                                      "concentration": ""}]))


class AutoControlScheduleTest(unittest.TestCase):
    def at(self, hour, minute=0):
        return datetime(2026, 11, 20, hour, minute)

    def test_default_window(self):
        self.assertFalse(auto_control_active(1, h(10), h(17), self.at(9, 59)))
        self.assertTrue(auto_control_active(1, h(10), h(17), self.at(10)))      # 起點含
        self.assertTrue(auto_control_active(1, h(10), h(17), self.at(16, 59)))
        self.assertFalse(auto_control_active(1, h(10), h(17), self.at(17)))     # 終點不含

    def test_disabled_overrides_window(self):
        self.assertFalse(auto_control_active(0, h(10), h(17), self.at(12)))

    def test_overnight_and_empty_and_null(self):
        self.assertTrue(auto_control_active(1, h(22), h(6), self.at(23)))
        self.assertTrue(auto_control_active(1, h(22), h(6), self.at(3)))
        self.assertFalse(auto_control_active(1, h(22), h(6), self.at(12)))
        self.assertFalse(auto_control_active(1, h(10), h(10), self.at(10)))
        self.assertFalse(auto_control_active(1, None, h(17), self.at(12)))


class SwitchReasonTest(unittest.TestCase):
    def test_reasons(self):
        self.assertEqual(switch_change_reason((1, "humidity", 100), 1, 160), "humidity")
        self.assertEqual(switch_change_reason((0, "keep_off", 100), 0, 160), "keep_off")
        self.assertEqual(switch_change_reason((1, "humidity", 100), 0, 160), "manual")   # 值不同
        self.assertEqual(switch_change_reason((1, "humidity", 100), 1, 5000), "manual")  # 太久以前
        self.assertEqual(switch_change_reason(None, 1, 160), "manual")


class PlanCommandsTest(unittest.TestCase):
    def test_latest_wins_older_superseded(self):
        run, updates = plan_commands([(1, "on", 10), (2, "off", 5)], 600)
        self.assertEqual(run, (2, "off"))
        self.assertEqual(updates, [(1, "superseded")])

    def test_expired_and_invalid(self):
        run, updates = plan_commands([(1, "on", 601), (2, "reboot", 1), (3, "on", 30)], 600)
        self.assertEqual(run, (3, "on"))
        self.assertEqual(sorted(updates), [(1, "expired"), (2, "invalid")])

    def test_nothing_valid(self):
        self.assertEqual(plan_commands([(1, "on", 9999)], 600), (None, [(1, "expired")]))
        self.assertEqual(plan_commands([], 600), (None, []))


class SwitchDecisionTest(unittest.TestCase):
    def d(self, **kw):
        from actor_logic import decide_switch
        args = dict(is_on=False, humidity=55, lower=50, upper=60, in_home=False,
                    away_only=True, auto_turn_off=1)
        args.update(kw)
        return decide_switch(**args)

    def test_away_turn_on_only_above_upper(self):
        self.assertEqual(self.d(humidity=60.1), (1, "humidity"))
        self.assertEqual(self.d(humidity=60)[0], None)        # 剛好 60 不算超過
        self.assertEqual(self.d(humidity=55)[0], None)

    def test_away_turn_off_at_or_below_lower(self):
        self.assertEqual(self.d(is_on=True, humidity=50), (0, "humidity"))
        self.assertEqual(self.d(is_on=True, humidity=50.1)[0], None)
        self.assertEqual(self.d(is_on=True, humidity=70)[0], None)

    def test_home_forces_off(self):
        self.assertEqual(self.d(in_home=True, is_on=True, humidity=80), (0, "home"))
        self.assertEqual(self.d(in_home=True, is_on=False, humidity=80)[0], None)

    def test_home_not_away_only(self):
        self.assertEqual(self.d(in_home=True, away_only=False, humidity=65), (1, "humidity"))

    def test_stale_humidity_does_nothing(self):
        self.assertEqual(self.d(humidity=None)[0], None)
        self.assertEqual(self.d(humidity=None, is_on=True)[0], None)

    def test_auto_turn_off_zero(self):
        self.assertEqual(self.d(auto_turn_off=0, humidity=40), (1, "always_on"))
        self.assertEqual(self.d(auto_turn_off=0, is_on=True, humidity=40)[0], None)

    def test_decision_slot_half_hour(self):
        from actor_logic import decision_slot
        t = lambda h, m: datetime(2026, 11, 20, h, m)
        self.assertEqual(decision_slot(t(8, 0), 30), decision_slot(t(8, 29), 30))
        self.assertNotEqual(decision_slot(t(8, 29), 30), decision_slot(t(8, 30), 30))
        self.assertNotEqual(decision_slot(t(8, 59), 30), decision_slot(t(9, 0), 30))


if __name__ == "__main__":
    unittest.main()
