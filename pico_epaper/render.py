"""把 today.collect() 的資料畫成 600x448、7 色的電子紙畫面（Pillow）。

畫布用調色盤模式，像素值就是面板顏色代碼；文字關閉反鋸齒，所以不會出現面板沒有的顏色。
預覽（在專案根目錄執行）：
python -m pico_epaper.render 輸出.png [--data 資料.json] [--bin 輸出.bin] [--font 檔案] [--number-font 檔案]
"""
import math
from datetime import date

from PIL import Image, ImageDraw, ImageFont

W, H = 600, 448
BLACK, WHITE, GREEN, BLUE, RED, YELLOW, ORANGE = range(7)
PALETTE = [0, 0, 0, 255, 255, 255, 0, 255, 0, 0, 0, 255, 255, 0, 0, 255, 255, 0, 255, 128, 0]
WEEK = "一二三四五六日"
LEFT, RIGHT = 32, 564   # 圖表左右邊界，兩側是溫度 / 溼度刻度
INTERVALS = 4           # 兩個刻度的格數相同，共用格線
AGENDA_W = 360          # 下方左欄（行程與待辦）寬度；右欄放未來 24 小時溫度

DEFAULTS = {
    "font_file": "pico_epaper/fonts/NotoSansTC-VF.ttf",         # 中文 / 一般文字
    "number_font_file": "pico_epaper/fonts/NotoSansTC-VF.ttf",  # 大數字
    "font_weight": 600,          # 只對可變字型（variable font）有效
    "number_font_weight": 700,
    "moderate_rain_mm": 10,      # 中雨下限（日雨量；沒有官方分界）
    "heavy_rain_mm": 80,         # 大雨下限（氣象署：24 小時 80 mm）
    "co2_alert_ppm": 1000,       # 達到就用紅字提醒（室內空品標準：8 小時平均 1000 ppm）
    "pm25_alert": 35,            # 達到就用紅字（室內空品標準：24 小時平均 35 µg/m³）
}


def rain_length(mm, moderate, heavy):
    """實測日雨量 → 雨線長度。"""
    return 26 if mm >= heavy else 16 if mm >= moderate else 8


def pack(img):
    """調色盤影像 → 每像素 4 bit，左邊像素在高 4 位元（面板格式）。"""
    px = img.tobytes()
    if img.size != (W, H) or img.mode != "P" or max(px) > ORANGE:
        raise ValueError("影像尺寸或顏色不符合面板")
    return bytes((a << 4) | b for a, b in zip(px[::2], px[1::2]))


def temp_axis(values):
    """溫度刻度的 (下限, 間隔)：選裝得下所有溫度的最小間隔，讓曲線盡量撐滿圖表。"""
    for step in (2, 3, 4, 5, 6, 8, 10, 15, 20):
        lo = math.floor(min(values) / step) * step
        if lo + INTERVALS * step >= max(values):
            return lo, step
    raise ValueError("溫度超出圖表範圍")


def hum_axis(values):
    """溼度刻度的 (下限, 間隔)，上限固定 100%。"""
    step = next(x for x in (10, 20, 25) if 100 - INTERVALS * x <= min(values))
    return 100 - INTERVALS * step, step


class Renderer:
    def __init__(self, data, config=None):
        self.data = data
        self.cfg = {**DEFAULTS, **(config or {})}
        self.img = Image.new("P", (W, H), WHITE)
        self.img.putpalette(PALETTE)
        self.d = ImageDraw.Draw(self.img)
        self.d.fontmode = "1"   # 關閉反鋸齒
        self.fonts = {}

    # ---- 基本元件 ----
    def font(self, size, number=False):
        key = (size, number)
        if key not in self.fonts:
            prefix = "number_font" if number else "font"
            f = ImageFont.truetype(self.cfg[prefix + "_file"], size)
            try:
                f.set_variation_by_axes([self.cfg[prefix + "_weight"]])
            except OSError:
                pass   # 一般（非可變）字型沒有粗細可調
            self.fonts[key] = f
        return self.fonts[key]

    def text(self, s, size, color, x, cy, anchor="l", max_w=W, number=False):
        """垂直中心在 cy；anchor = l / m / r；超過 max_w 自動縮小。"""
        while size > 10 and self.font(size, number).getlength(s) > max_w:
            size -= 1
        self.d.text((round(x), round(cy)), s, fill=color, font=self.font(size, number), anchor=anchor + "m")

    def clipped(self, s, size, color, x, cy, max_w):
        """放不下時在結尾加 …，不縮小字。"""
        font = self.font(size)
        if font.getlength(s) > max_w:
            while s and font.getlength(s + "…") > max_w:
                s = s[:-1]
            s = s.rstrip() + "…"
        self.text(s, size, color, x, cy)

    def box(self, x, y, w, h, color):
        self.d.rectangle((round(x), round(y), round(x) + round(w) - 1, round(y) + round(h) - 1), fill=color)

    def oval(self, x, y, w, h, color):
        self.d.ellipse((round(x), round(y), round(x + w), round(y + h)), fill=color)

    def dashed(self, pts, color, width, on, off):
        """虛線折線；虛線的節奏跨線段延續。"""
        pos = 0.0
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            length = math.hypot(x1 - x0, y1 - y0)
            t = 0.0
            while t < length:
                phase = pos % (on + off)
                drawing = phase < on
                step = max(0.01, min((on if drawing else on + off) - phase, length - t))
                if drawing:
                    a, b = t / length, (t + step) / length
                    self.d.line((round(x0 + (x1 - x0) * a), round(y0 + (y1 - y0) * a),
                                 round(x0 + (x1 - x0) * b), round(y0 + (y1 - y0) * b)),
                                fill=color, width=width)
                t += step
                pos += step

    def dots(self, x0, y0, x1, y1):
        n = int(max(abs(x1 - x0), abs(y1 - y0)) // 5)
        for i in range(n + 1):
            k = i / n if n else 0
            self.d.point((round(x0 + (x1 - x0) * k), round(y0 + (y1 - y0) * k)), fill=BLACK)

    # ---- 圖示（k 是縮放倍率）----
    def cloud(self, x, y, k):
        self.oval(x - 18 * k, y + 6 * k, 16 * k, 14 * k, BLACK)
        self.oval(x - 10 * k, y, 20 * k, 20 * k, BLACK)
        self.oval(x + 2 * k, y + 5 * k, 16 * k, 15 * k, BLACK)
        self.box(x - 10 * k, y + 12 * k, 20 * k, 8 * k + 1, BLACK)

    def rain_icon(self, x, y, length, k):
        """雲 + 雨線：實測，長短代表大小。"""
        self.cloud(x, y, k)
        w = max(2, round(3 * k))
        for dx in (-10, 0, 10):
            self.box(x + dx * k - w / 2, y + 22 * k, w, length * k, BLUE)

    def forecast_rain_icon(self, x, y, k):
        """雲 + 水滴：預報有雨，不分大小。"""
        self.cloud(x, y, k)
        for dx in (-11, 0, 11):
            cx, top = x + dx * k, y + 23 * k
            self.d.polygon([(cx, top), (cx - 3 * k, top + 7 * k), (cx + 3 * k, top + 7 * k)], fill=BLUE)
            self.oval(cx - 4 * k, top + 4 * k, 8 * k, 7 * k, BLUE)

    def sun(self, x, y, k):
        """無雨（不代表一定是晴天）。"""
        for i in range(8):
            c, s = math.cos(i * math.pi / 4), math.sin(i * math.pi / 4)
            self.d.line((round(x + 13 * k * c), round(y + 13 * k * s),
                         round(x + 19 * k * c), round(y + 19 * k * s)),
                        fill=ORANGE, width=max(2, round(3 * k)))
        self.oval(x - 10 * k, y - 10 * k, 20 * k, 20 * k, ORANGE)
        self.oval(x - 8 * k, y - 8 * k, 16 * k, 16 * k, YELLOW)

    # ---- 區塊 ----
    def header(self):
        day = date.fromisoformat(self.data["date"])
        self.box(0, 0, W, 34, BLACK)
        self.text("溫溼度與天氣", 22, WHITE, 12, 17)
        self.text(f"{day:%Y/%m/%d} 週{WEEK[day.weekday()]}", 19, YELLOW, 588, 17, "r")

    def current(self):
        for i, p in enumerate(self.data["panels"]):
            x = i * 300
            self.box(x + 10, 41, 6, 64, ORANGE if i == 0 else GREEN)
            self.text(p["label"], 22, BLACK, x + 24, 55, max_w=60)
            self.air(x, i == 0)
            if p["time"]:
                self.text(p["time"], 16, BLACK, x + 24, 81, max_w=60)
                self.text(f"{p['temp']:.1f}°C", 34, RED, x + 200, 56, "r", 120, True)
                self.text(f"{p['hum']:.0f}%", 34, BLUE, x + 290, 56, "r", 84, True)
            else:
                self.text("沒有最近的資料", 20, RED, x + 90, 55, max_w=200)
            if "forecast" in p:   # 室外：未來 24 小時預報的最低～最高，和觀測無關，一律顯示（「預報」只標一次）
                t, h = p["forecast"]["temp"], p["forecast"]["hum"]
                self.text(f"預報 {t[0]:.0f}~{t[1]:.0f}" if t else "預報 —", 15, BLACK, x + 200, 82, "r", 110)
                self.text(f"{h[0]:.0f}~{h[1]:.0f}" if h else "—", 15, BLACK, x + 290, 82, "r", 80)
            elif p.get("tmin") is None:   # 室內：剛過午夜或沒有資料，今天還沒有實測
                self.text("—", 15, BLACK, x + 200, 82, "r", 110)
                self.text("—", 15, BLACK, x + 290, 82, "r", 80)
            else:                 # 室內：今天實測的最低～最高
                self.text(f"{p['tmin']:.1f}~{p['tmax']:.1f}", 15, BLACK, x + 200, 82, "r", 110)
                self.text(f"{p['hmin']:.0f}~{p['hmax']:.0f}", 15, BLACK, x + 290, 82, "r", 80)
        self.box(299, 40, 1, 66, BLACK)
        self.box(0, 109, W, 1, BLACK)

    def air(self, x, indoor):
        """CO₂ 與 PM2.5；資料太舊或沒有資料時顯示「—」，超過標準用紅字。"""
        air = self.data.get("air") or {}
        pm = air.get("pm25_in" if indoor else "pm25_out")
        pm_text, pm_color = "PM2.5 —", BLACK
        if pm:
            pm_text = f"PM2.5 {pm['value']:.0f} µg/m³"
            if not indoor:
                pm_text += f"（{pm['time']}）"   # 環境部資料會延遲，標出時間
            if pm["value"] >= self.cfg["pm25_alert"]:
                pm_color = RED
        if not indoor:
            self.text(pm_text, 15, pm_color, x + 24, 100, max_w=266)
            return
        co2, co2_text, co2_color = air.get("co2"), "CO2 —", BLACK
        if co2:
            co2_text = f"CO2 {co2['value']:.0f} ppm"
            if co2["value"] >= self.cfg["co2_alert_ppm"]:
                # 室外 PM2.5 正常才建議開窗；太高或不知道時只提醒偏高
                outside = air.get("pm25_out")
                can_open = outside and outside["value"] < self.cfg["pm25_alert"]
                co2_text = f"CO2 {co2['value']:.0f} " + ("請開窗" if can_open else "偏高")
                co2_color = RED
        self.text(co2_text, 15, co2_color, x + 24, 100, max_w=130)
        self.text(pm_text, 15, pm_color, x + 290, 100, "r", 130)

    def x(self, hour):
        return LEFT + hour / 24 * self.day_w

    def line(self, field, axis, color, top, bottom):
        data, (lo, step) = self.data, axis

        def y(v):
            return bottom - (v - lo) / (step * INTERVALS) * (bottom - top)

        # 觀測：實線；缺資料超過 2 小時就斷開，不硬連
        for a, b in zip(data["observed"], data["observed"][1:]):
            if b["x"] - a["x"] <= 2:
                self.d.line((round(self.x(a["x"])), round(y(a[field])),
                             round(self.x(b["x"])), round(y(b[field]))), fill=color, width=3)
        # 預報：虛線；逐時之後接每 12 小時平均（水平線段）
        pts = [(self.x(p["x"]), y(p[field])) for p in data["hourly"]]
        for b in data["blocks"]:
            pts += [(self.x(b["x0"]), y(b[field])), (self.x(b["x1"]), y(b[field]))]
        self.dashed(pts, color, 2, 6, 3)

    def chart(self):
        """溫度（左刻度，紅）與溼度（右刻度，藍）畫在同一張圖。"""
        data, top, bottom = self.data, 156, 232
        for i, info in enumerate(data["days"]):
            day = date.fromisoformat(info["date"])
            name = ("昨天", "今天")[i] if i < 2 else f"{day.month}/{day.day} {WEEK[day.weekday()]}"
            self.text(name, 17, BLACK, LEFT + (i + 0.5) * self.day_w, 121, "m", self.day_w - 4)

        points = [p for key in ("observed", "hourly", "blocks") for p in data[key]]
        if not points:
            raise ValueError("沒有可畫的溫溼度資料")
        temp, hum = temp_axis([p["temp"] for p in points]), hum_axis([p["hum"] for p in points])

        self.box(4, 139, 14, 3, RED)
        self.text("溫度 °C", 13, BLACK, 22, 140)
        self.text("溼度 %", 13, BLACK, 578, 140, "r")
        self.box(582, 139, 14, 3, BLUE)
        for i in range(INTERVALS + 1):
            y = bottom - i / INTERVALS * (bottom - top)
            self.dots(LEFT, y, RIGHT, y)
            self.text(str(temp[0] + i * temp[1]), 13, RED, LEFT - 5, y, "r", 26)
            self.text(str(hum[0] + i * hum[1]), 13, BLUE, RIGHT + 6, y, "l", 28)
        for i in range(len(data["days"]) + 1):
            self.dots(self.x(i * 24), top, self.x(i * 24), bottom)
        now_x = self.x(data["now"])
        self.box(now_x, top - 4, 1, bottom - top + 5, BLACK)
        self.text("現在", 13, BLACK, now_x, 141, "m")
        self.line("hum", hum, BLUE, top, bottom)
        self.line("temp", temp, RED, top, bottom)

    # ---- 下方：左欄行程與待辦、右欄未來 24 小時溫度 ----
    def agenda_rows(self):
        """行程與待辦合成一張清單：(時間或標記, 文字, 顏色)；先未結束的行程，再待辦（逾期、今天優先）。"""
        a = self.data.get("agenda") or {"events": [], "calendar": "off", "todos": [], "todo_error": ""}
        events = [e for e in a["events"] if not e["ended"]] or a["events"][-1:]
        rows = [(e["time"], e["title"], BLUE) for e in events]
        order = {"逾期": 0, "今天": 1}
        for t in sorted(a["todos"], key=lambda t: order.get(t["when"], 2)):
            rows.append((t["when"] or "□", t["title"], RED if t["when"] == "逾期" else BLACK))
        notes = []
        if a["calendar"] == "error":
            notes.append("行事曆讀取失敗")
        elif a["calendar"] == "off":
            notes.append("未設定行事曆")
        if a["todo_error"]:
            notes.append(a["todo_error"])
        if not rows and not a["todo_error"] and a["calendar"] != "error":
            rows = [(None, "今天沒有行程和待辦", BLACK)]
        return rows, "、".join(notes)

    def agenda(self):
        x, w = 10, AGENDA_W
        self.box(x, 313, 5, 16, ORANGE)
        self.text("今日行程與待辦", 16, BLACK, x + 11, 321)
        rows, message = self.agenda_rows()
        if message:   # 讀取失敗等訊息放在標題右邊，不占用項目的空間
            self.text(message, 14, RED, x + w, 321, "r", w - 130)
        if len(rows) > 4:
            rows = rows[:3] + [(None, f"⋯ 還有 {len(rows) - 3} 項", BLACK)]
        for i, (when, label, color) in enumerate(rows):
            y = 342 + i * 21
            if when:
                self.text(when, 15, color, x, y, max_w=48)
                self.clipped(label, 15, BLACK, x + 52, y, w - 52)
            else:
                self.clipped(label, 15, BLACK, x, y, w)

    def upcoming(self):
        """未來 24 小時的逐時預報：(最低, 最高, [(時, 溫度)] 每 3 小時一點、共 8 點)；沒有預報時為 None。"""
        now = self.data["now"]
        pts = {round(p["x"]): p["temp"] for p in self.data["hourly"] if now - 1 < p["x"] <= now + 24}
        if not pts:
            return None
        start = math.ceil(now / 3) * 3
        marks = []
        for x in range(start, start + 24, 3):
            near = min(pts, key=lambda k: abs(k - x))
            if abs(near - x) <= 1.5:
                marks.append((x % 24, pts[near]))
        return min(pts.values()), max(pts.values()), marks

    def outlook(self):
        x0 = AGENDA_W + 26
        self.box(AGENDA_W + 18, 314, 1, 98, BLACK)
        self.box(x0, 313, 5, 16, RED)
        self.text("未來 24 小時", 16, BLACK, x0 + 11, 321)
        info = self.upcoming()
        if info is None:
            self.text("沒有預報", 20, RED, x0, 360)
            return
        lo, hi, marks = info
        self.text(f"{lo:.0f}~{hi:.0f}°C", 36, RED, x0, 355, max_w=W - x0 - 4, number=True)
        if not marks:
            return
        step = (W - 4 - x0) / len(marks)
        for i, (hour, t) in enumerate(marks):
            cx = x0 + (i + 0.5) * step
            color = BLUE if t == lo else RED if t == hi else BLACK
            self.text(f"{hour}時" if i == 0 else str(hour), 12, BLACK, cx, 384, "m", step)
            self.text(f"{t:.0f}", 16, color, cx, 401, "m", step, True)

    def rain_row(self):
        for i, info in enumerate(self.data["days"]):
            cx = LEFT + (i + 0.5) * self.day_w
            note = "—"
            if info["kind"] == "observed":
                if info["mm"] > 0:
                    length = rain_length(info["mm"], self.cfg["moderate_rain_mm"], self.cfg["heavy_rain_mm"])
                    self.rain_icon(cx, 238, length, 1.05)
                else:
                    self.sun(cx, 263, 1.05)
                note = f"{info['mm']:.1f}mm"
            elif info["kind"] == "forecast":
                if info["rain"]:
                    self.forecast_rain_icon(cx, 240, 1.05)
                else:
                    self.sun(cx, 263, 1.05)
                if info["until"]:
                    note = f"至{info['until']}時"
                elif info["pop"] is not None:
                    note = f"{info['pop']}%"
            else:
                self.text("?", 30, BLACK, cx, 263, "m")
            self.text(note, 15, BLACK, cx, 298, "m", self.day_w - 2)

    def legend(self):
        moderate, heavy = self.cfg["moderate_rain_mm"], self.cfg["heavy_rain_mm"]
        self.box(0, 417, W, 1, BLACK)
        self.text("實線觀測 虛線預報", 13, BLACK, 6, 433, max_w=116)
        x = 126
        for length, label, width in ((8, f"小雨<{moderate}", 90), (16, f"中雨<{heavy}", 90),
                                     (26, f"大雨≥{heavy}mm", 112)):
            self.rain_icon(x + 12, 419, length, 0.55)
            self.text(label, 13, BLACK, x + 27, 433, max_w=width - 30)
            x += width
        self.forecast_rain_icon(x + 12, 422, 0.55)
        self.text("預報有雨", 13, BLACK, x + 27, 433, max_w=60)
        self.sun(x + 106, 433, 0.6)
        self.text("無雨", 13, BLACK, x + 122, 433, max_w=40)

    def render(self):
        self.day_w = (RIGHT - LEFT) / len(self.data["days"])
        self.header()
        self.current()
        self.chart()
        self.rain_row()
        self.box(0, 308, W, 1, BLACK)
        self.agenda()
        self.outlook()
        self.legend()
        return self.img


def render(data, config=None):
    return Renderer(data, config).render()


def main():
    import argparse
    import json

    ap = argparse.ArgumentParser(description="畫電子紙畫面（預覽或給 USB 更新用）")
    ap.add_argument("png")
    ap.add_argument("--data", help="用 JSON 測試資料畫圖，不查詢任何來源")
    ap.add_argument("--bin", help="同時輸出面板格式")
    ap.add_argument("--font")
    ap.add_argument("--number-font")
    ap.add_argument("--moderate-rain-mm", type=float)
    ap.add_argument("--heavy-rain-mm", type=float)
    args = ap.parse_args()

    config = {}
    if args.data:
        with open(args.data, encoding="utf-8") as f:
            data = json.load(f)
    else:
        from common import load_setting
        from pico_epaper.agenda import collect_agenda
        from pico_epaper.today import collect
        setting = load_setting("AQDC-epaper.json")
        config = dict(setting.get("render", {}))
        data = {**collect(), "agenda": collect_agenda(setting)}
    for key, value in (("font_file", args.font), ("number_font_file", args.number_font),
                       ("moderate_rain_mm", args.moderate_rain_mm), ("heavy_rain_mm", args.heavy_rain_mm)):
        if value is not None:
            config[key] = int(value) if isinstance(value, float) and value.is_integer() else value

    image = render(data, config)
    body = pack(image)   # 順便確認尺寸與顏色符合面板
    image.save(args.png)
    if args.bin:
        with open(args.bin, "wb") as f:
            f.write(body)


if __name__ == "__main__":
    main()
