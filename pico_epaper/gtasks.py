"""讀取 Google Tasks 今天要處理的待辦（唯讀）。

授權檔 setting/google-tasks.json（權限 600）由 gtasks_auth.py 產生，內容等於密碼：
不進版控，也不寫進 log 或錯誤訊息。
"""
import json
from datetime import date
from urllib.parse import quote

import requests
from loguru import logger

SCOPE = "https://www.googleapis.com/auth/tasks.readonly"
TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://tasks.googleapis.com/tasks/v1/"
DEFAULT_FILE = "setting/google-tasks.json"
TIMEOUT = (10, 20)
MAX_REQUESTS = 60   # 一次更新最多送出的查詢數，超過就當作失敗，避免顯示不完整的清單


class AuthExpired(Exception):
    """授權過期或被撤銷，需要重新執行 setup-google-tasks.ps1。"""


class ApiError(Exception):
    """API 回應異常；只帶 HTTP 狀態碼，不帶回應內容。"""

    def __init__(self, status):
        super().__init__(f"HTTP {status}")
        self.status = status


def access_token(cred):
    """用 refresh token 換取短期的 access token（只放在記憶體）。"""
    r = requests.post(TOKEN_URL, timeout=TIMEOUT, allow_redirects=False, data={
        "client_id": cred["client_id"], "client_secret": cred["client_secret"],
        "refresh_token": cred["refresh_token"], "grant_type": "refresh_token"})
    if r.status_code != 200:
        try:
            error = r.json().get("error")
        except (ValueError, AttributeError):
            error = None
        if error == "invalid_grant":
            raise AuthExpired()
        raise ApiError(r.status_code)
    return r.json()["access_token"]


class Client:
    def __init__(self, token):
        self.headers = {"Authorization": "Bearer " + token}
        self.requests = 0

    def items(self, path, **params):
        """逐頁取得所有項目。"""
        while True:
            self.requests += 1
            if self.requests > MAX_REQUESTS:
                raise RuntimeError("too many requests")
            r = requests.get(API + path, params=params, headers=self.headers,
                             timeout=TIMEOUT, allow_redirects=False)
            if r.status_code != 200:
                raise ApiError(r.status_code)
            data = r.json()
            yield from data.get("items", [])
            if not data.get("nextPageToken"):
                return
            params["pageToken"] = data["nextPageToken"]

    def task_lists(self):
        return list(self.items("users/@me/lists", maxResults=1000))

    def tasks(self, list_id):
        return list(self.items(f"lists/{quote(list_id, safe='')}/tasks", maxResults=100,
                               showCompleted="false", showAssigned="true"))


def select(tasks, today):
    """挑出今天要看的待辦：逾期（舊的在前）→ 今天到期 → 沒有日期；未來才到期的不顯示。

    Tasks API 的 due 只有日期有意義（時間會被捨棄），所以直接取日期、不換算時區。
    """
    out = []
    for task in tasks:
        title = (task.get("title") or "").strip()
        if not title or task.get("status") == "completed" or task.get("deleted"):
            continue
        due = date.fromisoformat(task["due"][:10]) if task.get("due") else None
        if due is None:
            out.append((2, date.max, "", title))
        elif due < today:
            out.append((0, due, "逾期", title))
        elif due == today:
            out.append((1, due, "今天", title))
    out.sort(key=lambda x: x[:2])   # 同一組內維持 Google 的順序
    return [{"when": when, "title": title} for _, _, when, title in out]


def load(path, today):
    """回傳 (待辦, 狀態)；狀態：off 未設定、ok、expired 授權失效、error 其他失敗。"""
    try:
        with open(path, encoding="utf-8") as f:
            cred = json.load(f)
    except FileNotFoundError:
        return [], "off"
    except (OSError, ValueError) as e:
        logger.error(f"讀取 Google Tasks 授權檔失敗：{type(e).__name__}")
        return [], "error"
    try:
        client = Client(access_token(cred))
        tasks = [t for tl in client.task_lists() for t in client.tasks(tl["id"])]
        return select(tasks, today), "ok"
    except AuthExpired:
        logger.error("Google Tasks 授權已失效，請重新執行 setup-google-tasks.ps1")
        return [], "expired"
    except ApiError as e:
        logger.error(f"讀取 Google Tasks 失敗：{e}")
    except Exception as e:
        # 只記例外類型；訊息可能含授權資訊或待辦內容
        logger.error(f"讀取 Google Tasks 失敗：{type(e).__name__}")
    return [], "error"
