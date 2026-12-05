"""電子紙畫面的資料，只查詢、不寫入。server.py 呼叫 collect()；show-today.ps1 經 ssh stdin 執行並取得 JSON。

- 目前與今天的溫溼度、昨天 0 時到現在的室外逐時觀測：AQDC 資料庫
- 昨天 / 今天的實測雨量、未來溫溼度與天氣預報：氣象署開放資料（只用氣象署）

圖表時間 x 一律是「昨天 0 時起算的小時數」。
"""
import json
import sys
from datetime import datetime, timedelta

import requests

from common import cwa_stations, db_connect, load_home_setting, redact, table_name

FORECAST_3D = "F-D0047-053"   # 新竹市各區未來 3 天（逐時 / 3 小時）
FORECAST_1W = "F-D0047-055"   # 新竹市各區未來 1 週（每 12 小時）
TOWN = "東區"                 # 國三S103K 所在的區
DAYS = 5                      # 昨天、今天、未來 3 天
INDOOR_MAX_MINUTES = 15       # 室內 CO₂ / PM2.5 超過這個時間沒更新就不顯示
INDOOR_TEMP_MAX_MINUTES = 60  # 室內溫溼度超過這個時間沒更新就不顯示目前值
OUTDOOR_MAX_MINUTES = 180     # 環境部每小時一筆，發布也會延遲


class DataError(Exception):
    """查不到資料；訊息已遮蔽金鑰，可以直接寫進 log。"""


def forecast_range(rows, now, key, hours=24):
    """從現在起 hours 小時內逐時預報 key（Temperature / RelativeHumidity）的 (最低, 最高)；
    rows 是 [(時間, 結束, {key: ...}), ...]，只用最新一份預報。包含目前這個小時的預報點；沒有資料時回傳 None。"""
    start, end = now - timedelta(hours=1), now + timedelta(hours=hours)
    values = []
    for begin, _, v in rows:
        if start < begin <= end:
            try:
                values.append(float(v[key]))
            except (KeyError, TypeError, ValueError):
                pass
    return (min(values), max(values)) if values else None


def collect():
    """查詢並整理畫面需要的所有資料。"""
    setting = load_home_setting()
    conn = db_connect(setting, read_timeout=20)
    try:
        return _collect(setting, conn.cursor())
    finally:
        conn.close()


def _collect(setting, cur):
    KEY = setting["cwa"]["params"]["Authorization"]
    STATION = cwa_stations(setting)[0]["id"]
    cur.execute("SELECT NOW()")
    now = cur.fetchone()[0]
    today0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
    start = today0 - timedelta(days=1)

    def hours(dt):
        return round((dt - start).total_seconds() / 3600, 3)

    def parse_time(text):
        # 氣象署時間是 +08:00，與主機時區（Asia/Taipei）相同，去掉時區直接比較
        return datetime.fromisoformat(text).replace(tzinfo=None)

    def cwa(dataset, **params):
        try:
            r = requests.get("https://opendata.cwa.gov.tw/api/v1/rest/datastore/" + dataset,
                             params={"Authorization": KEY, **params}, timeout=30)
            r.raise_for_status()
            return r.json()["records"]
        except (requests.RequestException, ValueError, KeyError) as e:
            # 訊息與 traceback 可能含金鑰：先遮蔽，並用 from None 切斷原始例外
            raise DataError(redact(f"{dataset} 查詢失敗：{e}", [KEY])) from None

    # ---- 目前與今天的溫溼度 ----
    def current(label, table, tcol, temp, hum, source, max_minutes):
        """目前值：最近 max_minutes 分鐘內最新的一筆（可以是昨天，剛過午夜時今天常常還沒有資料）；
        範圍：今天 0 時起的最低～最高，今天還沒有資料時為 None。"""
        # 氣象署以 -99 等負值表示缺值，這裡一併排除
        valid = f"`{temp}` > -50 AND `{hum}` BETWEEN 0 AND 100"
        cur.execute(f"SELECT MIN(`{temp}`), MAX(`{temp}`), MIN(`{hum}`), MAX(`{hum}`) "
                    f"FROM `{table}` WHERE `{tcol}` >= CURDATE() AND {valid}")
        row = cur.fetchone()
        cur.execute(f"SELECT `{tcol}`, `{temp}`, `{hum}` FROM `{table}` "
                    f"WHERE `{tcol}` BETWEEN NOW() - INTERVAL %s MINUTE AND NOW() + INTERVAL 5 MINUTE AND {valid} "
                    f"ORDER BY `{tcol}` DESC LIMIT 1", (max_minutes,))
        last = cur.fetchone()
        if not last:
            return {"label": label, "source": source, "time": None}
        tmin, tmax, hmin, hmax = (None if v is None else float(v) for v in row)
        return {"label": label, "source": source, "time": last[0].strftime("%H:%M"),
                "temp": float(last[1]), "hum": float(last[2]),
                "tmin": tmin, "tmax": tmax, "hmin": hmin, "hmax": hmax}

    # ---- CO₂ 與 PM2.5 ----
    def latest(table, column, max_minutes, low, high):
        """最近 max_minutes 分鐘內最新的合理數值；太舊或沒有資料則為 None。"""
        cur.execute(f"SELECT time, `{column}` FROM `{table}` "
                    f"WHERE time BETWEEN NOW() - INTERVAL %s MINUTE AND NOW() + INTERVAL 5 MINUTE "
                    f"AND `{column}` BETWEEN %s AND %s ORDER BY time DESC LIMIT 1",
                    (max_minutes, low, high))
        row = cur.fetchone()
        return {"value": float(row[1]), "time": row[0].strftime("%H:%M")} if row else None

    # ---- 室外逐時觀測（昨天 0 時起）----
    def observed():
        cur.execute(f"SELECT DateTime, AirTemperature, RelativeHumidity "
                    f"FROM `{table_name(setting, 'cwa_Home')}` "
                    f"WHERE DateTime >= CURDATE() - INTERVAL 1 DAY AND DateTime <= NOW() "
                    f"AND AirTemperature > -50 AND RelativeHumidity BETWEEN 0 AND 100 "
                    f"ORDER BY DateTime")
        return [{"x": hours(t), "temp": float(a), "hum": float(h)} for t, a, h in cur.fetchall()]

    # ---- 實測雨量：昨天 = Past2days（前 1 日 0 時至今）- Now（本日 0 時至今）----
    def rainfall():
        """回傳 (昨天 mm, 今天 mm)；缺值為 None。"""
        stations = cwa("O-A0002-001", StationId=STATION).get("Station") or []
        if not stations or parse_time(stations[0]["ObsTime"]["DateTime"]).date() != now.date():
            return None, None

        def mm(name):
            v = stations[0]["RainfallElement"][name]["Precipitation"]
            if v == "T":          # 微量
                return 0.1
            try:
                v = float(v)
            except (TypeError, ValueError):
                return None
            return v if v >= 0 else None   # 負值代表缺值

        today_mm, two_days = mm("Now"), mm("Past2days")
        if today_mm is None or two_days is None:
            return None, today_mm
        return max(0.0, round(two_days - today_mm, 1)), today_mm

    # ---- 預報 ----
    def forecast(dataset):
        """回傳 {要素名稱: [(開始, 結束或 None, 值 dict), ...]}"""
        locs = cwa(dataset, LocationName=TOWN)["Locations"][0]["Location"]
        loc = next((x for x in locs if x["LocationName"] == TOWN), None)
        if loc is None:
            raise DataError(f"{dataset} 沒有 {TOWN} 的預報")
        out = {}
        for el in loc["WeatherElement"]:
            rows = []
            for t in el["Time"]:
                begin = parse_time(t.get("DataTime") or t["StartTime"])
                end = parse_time(t["EndTime"]) if t.get("EndTime") else None
                rows.append((begin, end, t["ElementValue"][0]))
            out[el["ElementName"]] = rows
        return out

    def forecast_lines(f3, f1, after):
        """hourly：逐時 / 3 小時預報；blocks：之後每 12 小時的平均值（x0~x1 區間）。"""
        hum = {b: v["RelativeHumidity"] for b, _, v in f3["相對濕度"]}
        hourly = [{"x": hours(b), "temp": float(v["Temperature"]), "hum": float(hum[b])}
                  for b, _, v in f3["溫度"] if b in hum and after < hours(b) <= DAYS * 24]
        last = hourly[-1]["x"] if hourly else after
        hum12 = {b: v["RelativeHumidity"] for b, _, v in f1["平均相對濕度"]}
        blocks = []
        for b, e, v in f1["平均溫度"]:
            x0, x1 = max(hours(b), last), min(hours(e), DAYS * 24)
            if b in hum12 and x0 < x1:
                blocks.append({"x0": x0, "x1": x1,
                               "temp": float(v["Temperature"]), "hum": float(hum12[b])})
        return hourly, blocks

    def forecast_day(f3, f1, day):
        """某一天的預報：是否有雨、最高降雨機率（沒提供則 None）、資料只到幾時（整天都有則 None）。"""
        end = day + timedelta(days=1)

        def overlap(rows):
            return [r for r in rows if r[0] < end and r[1] > max(day, now)]

        def by_start(rows):
            return [r for r in rows if day <= r[0] < end]

        until = None
        wx = overlap(f3["天氣現象"])
        if wx and max(r[1] for r in wx) >= end:
            pops = overlap(f3["3小時降雨機率"])
        elif by_start(f1["天氣現象"]):
            # 12 小時預報的夜間（18~06 時）跨日，算在開始的那一天
            wx, pops = by_start(f1["天氣現象"]), by_start(f1["12小時降雨機率"])
        else:
            wx, pops = overlap(f1["天氣現象"]), overlap(f1["12小時降雨機率"])
            if wx:
                until = max(r[1] for r in wx).strftime("%H")
        if not wx:
            return {"kind": "none"}
        values = [int(r[2]["ProbabilityOfPrecipitation"]) for r in pops
                  if str(r[2]["ProbabilityOfPrecipitation"]).isdigit()]
        return {"kind": "forecast", "rain": any("雨" in r[2]["Weather"] for r in wx),
                "pop": max(values) if values else None, "until": until}

    f3, f1 = forecast(FORECAST_3D), forecast(FORECAST_1W)
    obs = observed()
    hourly, blocks = forecast_lines(f3, f1, max(hours(now), obs[-1]["x"] if obs else 0))
    yesterday_mm, today_mm = rainfall()

    outdoor = current("室外", table_name(setting, "cwa_Home"), "DateTime",
                      "AirTemperature", "RelativeHumidity", "氣象署", OUTDOOR_MAX_MINUTES)
    # 畫面上的室外溫溼度範圍用未來 24 小時的預報
    outdoor["forecast"] = {"temp": forecast_range(f3["溫度"], now, "Temperature"),
                           "hum": forecast_range(f3["相對濕度"], now, "RelativeHumidity")}

    days = []
    for i in range(DAYS):
        day = start + timedelta(days=i)
        if i == 0:
            info = {"kind": "none"} if yesterday_mm is None else {"kind": "observed", "mm": yesterday_mm}
        elif i == 1:
            info = forecast_day(f3, f1, day)
            # 已經下雨就顯示實測大小；還沒下但預報稍晚有雨，顯示預報
            if today_mm is not None and (today_mm > 0 or not info.get("rain")):
                info = {"kind": "observed", "mm": today_mm}
        else:
            info = forecast_day(f3, f1, day)
        days.append({"date": day.strftime("%Y-%m-%d"), **info})

    return {
        "date": now.strftime("%Y-%m-%d"), "now": hours(now),
        "panels": [
            current("室內", "home_dht22", "time", "temperature", "humidity", "DHT22", INDOOR_TEMP_MAX_MINUTES),
            outdoor,
        ],
        "air": {
            "co2": latest("home_mhz19b", "co2", INDOOR_MAX_MINUTES, 300, 5000),
            "pm25_in": latest("home_pms7003", "pm2_5", INDOOR_MAX_MINUTES, 0, 1000),
            "pm25_out": latest(table_name(setting, "epa_Home"), "PM2_5", OUTDOOR_MAX_MINUTES, 0, 1000),
        },
        "observed": obs, "hourly": hourly, "blocks": blocks, "days": days,
    }


if __name__ == "__main__":
    try:
        print(json.dumps(collect()))
    except DataError as e:
        sys.exit(str(e))
