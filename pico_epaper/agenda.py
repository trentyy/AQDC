"""今天的行事曆（iCal 私人網址）與待辦（Google Tasks、文字檔），只讀取、不寫入。

iCal 私人網址等於密碼：只放在 setting/AQDC-epaper.json（權限 600），不寫進 log 或錯誤訊息。
"""
import unicodedata
from datetime import datetime, time, timedelta
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import icalendar
import recurring_ical_events
import requests
from loguru import logger

from pico_epaper import gtasks

TZ = ZoneInfo("Asia/Taipei")
MAX_ICS_BYTES = 10 * 1024 * 1024
MAX_TODO_BYTES = 64 * 1024
DEFAULT_TODO_FILE = "setting/epaper-todo.txt"


def clean(text):
    """換行與連續空白合併成一個空白，並移除字型通常沒有的 emoji 與控制字元。"""
    text = " ".join(str(text).split())
    return "".join(c for c in text if unicodedata.category(c) not in ("So", "Sk", "Cc", "Cf", "Cs", "Co", "Cn")
                   and not "︀" <= c <= "️").strip()


def parse_todos(text):
    """一行一項；空白行、# 開頭的註解、[x] 已完成的項目不顯示。"""
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith(("- ", "* ")):
            line = line[2:].lstrip()
        if line[:3].lower() == "[x]":
            continue
        if line.startswith("[ ]"):
            line = line[3:]
        line = clean(line)
        if line:
            out.append(line)
    return out


def load_todos(path):
    """檔案不存在視為沒有待辦；讀取失敗回傳 None。"""
    try:
        with open(path, "rb") as f:
            return parse_todos(f.read(MAX_TODO_BYTES).decode("utf-8-sig", "replace"))
    except FileNotFoundError:
        return []
    except OSError as e:
        logger.error(f"讀取待辦檔失敗：{type(e).__name__}")
        return None


def _local(value):
    """日期 / 時間 → 台北時間的 datetime；沒有時區的時間視為台北時間。"""
    if not isinstance(value, datetime):
        return datetime.combine(value, time.min, TZ)
    return value.replace(tzinfo=TZ) if value.tzinfo is None else value.astimezone(TZ)


def parse_events(ics, now):
    """取出 now 當天（台北時間）的行程，含重複行程；全天在前，其餘依開始時間排序。"""
    day0 = datetime.combine(now.astimezone(TZ).date(), time.min, TZ)
    day1 = day0 + timedelta(days=1)
    found = []
    for cal in icalendar.Calendar.from_ical(ics, multiple=True):
        for ev in recurring_ical_events.of(cal).between(day0, day1):
            if str(ev.get("STATUS", "")).upper() == "CANCELLED":
                continue
            raw = ev["DTSTART"].dt
            start = _local(raw)
            all_day = not isinstance(raw, datetime)
            if "DTEND" in ev:
                end = _local(ev["DTEND"].dt)
            elif "DURATION" in ev:
                end = start + ev["DURATION"].dt
            else:
                end = start + timedelta(days=1) if all_day else start
            # 前一天結束在今天 0 時、或明天 0 時才開始的不算今天
            if start >= day1 or (end <= day0 and start < day0):
                continue
            if all_day or (start <= day0 and end >= day1):
                label, order = "全天", day0 - timedelta(seconds=1)
            elif start < day0:
                label, order = f"~{end:%H:%M}", day0
            else:
                label, order = f"{start:%H:%M}", start
            title = clean(ev.get("SUMMARY", "")) or "（無標題）"
            found.append((order, label, title, label != "全天" and end <= now))
    found.sort(key=lambda x: (x[0], x[2]))
    return [{"time": label, "title": title, "ended": ended} for _, label, title, ended in found]


def download(url):
    """下載 iCal；例外訊息可能含私人網址，呼叫端不可以記錄訊息內容。"""
    if url.startswith("webcal://"):
        url = "https://" + url[len("webcal://"):]
    if urlsplit(url).scheme != "https":
        raise ValueError("https only")
    # 不跟隨轉址，避免私人網址被帶到其他網站或未加密的連線
    with requests.get(url, timeout=(10, 20), stream=True, allow_redirects=False) as r:
        if r.status_code != 200:
            raise ValueError("unexpected status")
        body = bytearray()
        for chunk in r.iter_content(65536):
            body += chunk
            if len(body) > MAX_ICS_BYTES:
                raise ValueError("too large")
    return bytes(body)


def load_events(urls, now):
    """回傳 (行程, 狀態)；狀態：off 未設定、ok 全部成功、error 有任何一個讀取失敗。"""
    if not urls:
        return [], "off"
    events, status = [], "ok"
    for i, url in enumerate(urls, 1):
        try:
            events += parse_events(download(url), now)
        except Exception as e:
            # 只記錄第幾個與例外類型，不記網址與行程內容
            logger.error(f"第 {i} 個行事曆讀取失敗：{type(e).__name__}")
            status = "error"
    # 多個行事曆合併後重排：全天 → 從昨天延續的（~時間）→ 依開始時間
    events.sort(key=lambda e: (0 if e["time"] == "全天" else 1 if e["time"][0] == "~" else 2, e["time"], e["title"]))
    return events, status


TASKS_ERRORS = {"expired": "Google 授權已失效", "error": "Google Tasks 讀取失敗"}


def collect_todos(cfg, today):
    """合併 Google Tasks 與待辦檔；回傳 (待辦, 錯誤訊息)。其中一個失敗時，另一個仍會顯示。"""
    tasks, status = gtasks.load(cfg.get("google_tasks_file") or gtasks.DEFAULT_FILE, today)
    todos = [{"when": t["when"], "title": clean(t["title"]) or "（無標題）"} for t in tasks]
    from_file = load_todos(cfg.get("todo_file") or DEFAULT_TODO_FILE)
    todos += [{"when": "", "title": t} for t in from_file or []]
    return todos, TASKS_ERRORS.get(status) or ("待辦檔讀取失敗" if from_file is None else "")


def collect_agenda(cfg, now=None):
    now = now or datetime.now(TZ)
    events, status = load_events(cfg.get("calendar_urls") or [], now)
    todos, todo_error = collect_todos(cfg, now.astimezone(TZ).date())
    return {"events": events, "calendar": status, "todos": todos, "todo_error": todo_error}
