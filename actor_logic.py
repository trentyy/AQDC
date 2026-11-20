"""actor.py 的純邏輯（不依賴資料庫與雲端 API，方便單元測試）。"""
from datetime import datetime, timedelta
from typing import List, Optional, Tuple


def is_in_time_range(cur: timedelta, start: timedelta, end: timedelta) -> bool:
    """cur 是否落在 [start, end)。

    - 起點含、終點不含（原本是兩端都不含，整點那一分鐘會漏掉）
    - start > end 視為跨午夜，例如 22:00~06:00
    - start == end 視為空區間
    """
    if start < end:
        return start <= cur < end
    if start > end:
        return cur >= start or cur < end
    return False


def pick_state(states: List[dict], cur: timedelta, in_home: bool) -> dict:
    """依時間與在家狀態挑出要套用的狀態設定。

    都不符合時，明確退回 state 編號最小的那一筆（與舊版行為相同，
    舊版是靠 for 迴圈變數殘留的最後一筆，而 states 以 state DESC 排序）。
    states 為空時丟出 ValueError，由主迴圈記錄後略過這一輪。
    """
    if not states:
        raise ValueError("table actor_RD-200HH1 has no state rows")
    for state in states:
        if (is_in_time_range(cur, state["start_time"], state["end_time"])
                and bool(state["in_home"]) == in_home):
            return state
    return min(states, key=lambda s: s["state"])


class PresenceDetector:
    """以 CO2 判斷是否在家，加入平均、遲滯、離家延遲與資料新鮮度檢查。

    - 進入在家：最近 window_minutes 的平均 CO2 > home_ppm
    - 離開在家：平均 CO2 < away_ppm 且持續 away_minutes 分鐘
    - away_ppm ~ home_ppm 之間維持原狀態（遲滯），避免開窗或短暫外出造成來回切換
    - 最新一筆資料超過 stale_minutes 沒更新 -> 感測器可能壞了，維持原狀態
    """

    def __init__(self, home_ppm=600, away_ppm=500, away_minutes=30,
                 window_minutes=10, stale_minutes=15, initial=True):
        self.home_ppm = home_ppm
        self.away_ppm = away_ppm
        self.away_minutes = away_minutes
        self.window_minutes = window_minutes
        self.stale_minutes = stale_minutes
        self.in_home = initial  # 開機且沒有可用資料時，保守地當作在家
        self.stale = False
        self._away_since: Optional[datetime] = None

    def update(self, samples: List[Tuple[datetime, Optional[float]]], now: datetime) -> bool:
        """samples: [(時間, co2), ...]，由新到舊。回傳目前是否在家。"""
        valid = [(t, c) for t, c in samples if c is not None and c >= 300]
        if not valid or now - valid[0][0] > timedelta(minutes=self.stale_minutes):
            self.stale = True
            self._away_since = None
            return self.in_home
        self.stale = False

        window = [c for t, c in valid
                  if now - t <= timedelta(minutes=self.window_minutes)]
        # 最新資料比平均視窗舊但未達 stale 時，直接用最新一筆
        avg = sum(window) / len(window) if window else valid[0][1]

        if not self.in_home:
            if avg > self.home_ppm:
                self.in_home = True
            self._away_since = None
        else:
            if avg < self.away_ppm:
                if self._away_since is None:
                    self._away_since = now
                if now - self._away_since >= timedelta(minutes=self.away_minutes):
                    self.in_home = False
                    self._away_since = None
            else:
                self._away_since = None
        return self.in_home


def decision_slot(now: datetime, interval_minutes: int):
    """回傳目前所在的判定時段（以當天 0 點起每 interval_minutes 分鐘為一格）。
    interval_minutes <= 0 代表每次都判定，回傳 None 以外的唯一值即可，由呼叫端處理。"""
    return (now.date(), (now.hour * 60 + now.minute) // interval_minutes)


def decide_switch(is_on: bool, humidity, lower, upper, in_home: bool,
                  away_only: bool = False, auto_turn_off: int = 1):
    """依在家狀態與濕度決定開關。回傳 (動作, 原因)，動作為 1 開 / 0 關 / None 不動。

    - away_only 且在家：保持關機（原因 "home"）
    - 開機中：auto_turn_off=1 且濕度 <= lower 才關機（原因 "humidity"）
    - 關機中：auto_turn_off=0 一律開機（原因 "always_on"）；否則濕度 > upper 才開機（原因 "humidity"）
    - 濕度為 None（資料失效）時，不做濕度相關的動作
    """
    if away_only and in_home:
        return (0, "home") if is_on else (None, "home")
    if is_on:
        if auto_turn_off == 1 and humidity is not None and humidity <= lower:
            return 0, "humidity"
        return None, "humidity"
    if auto_turn_off == 0:
        return 1, "always_on"
    if humidity is not None and humidity > upper:
        return 1, "humidity"
    return None, "humidity"


def auto_control_active(enabled, start, end, now: datetime) -> bool:
    """自動開關是否在作用：已啟用，且現在落在排程 [start, end)（支援跨午夜；start == end 為空區間）。

    start / end 為 timedelta（資料庫 TIME 欄位）；任一為 None 時視為沒有排程，不作用。
    """
    if not enabled or start is None or end is None:
        return False
    cur = timedelta(hours=now.hour, minutes=now.minute)
    return is_in_time_range(cur, start, end)


def switch_change_reason(pending, new_value, now: float, max_age: float = 900) -> str:
    """機器開關狀態改變時，判斷是誰造成的（供開關紀錄使用）。

    pending: 我們最近一次成功送出的開關指令 (值, 原因, 時間) 或 None；
    若指令的值與實際變成的值相同、且在 max_age 秒內，原因就是該指令的原因，否則視為手動操作。
    """
    if pending is not None:
        value, reason, sent_at = pending
        if value == new_value and now - sent_at <= max_age:
            return reason
    return "manual"


def plan_commands(rows, ttl_seconds: float):
    """整理 Portal 送來的一次性開關指令（資料表 actor_command 中 status='pending' 的列）。

    rows: [(id, command, age_seconds), ...]，command 為 'on' / 'off'。
    回傳 (要執行的 (id, command) 或 None, [(id, 新狀態), ...])：
    - 超過 ttl_seconds 的指令作廢（expired），避免雲端 / actor 離線很久後突然開關機
    - 指令內容不是 on / off 的標記 invalid
    - 其餘有效指令只執行 id 最大（最新）的一筆，較舊的標記 superseded
    """
    valid, updates = [], []
    for cid, command, age in sorted(rows, key=lambda r: r[0]):
        if command not in ("on", "off"):
            updates.append((cid, "invalid"))
        elif age > ttl_seconds:
            updates.append((cid, "expired"))
        else:
            valid.append((cid, command))
    if not valid:
        return None, updates
    updates.extend((cid, "superseded") for cid, _ in valid[:-1])
    return valid[-1], updates
