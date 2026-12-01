"""取得 Google Tasks 的唯讀授權，存成 setting/google-tasks.json。

由 setup-google-tasks.ps1 在 AQDC 主機上執行：
- OAuth 用戶端的 JSON 從 stdin 傳入，不另外存檔。
- 在 127.0.0.1 等待 Google 的登入結果；使用者電腦的瀏覽器經 SSH 通道連進來。
- 使用 PKCE（S256）與 state；授權碼、token 不會印出來，也不寫進 log。
"""
import argparse
import base64
import hashlib
import hmac
import json
import os
import secrets
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

import requests

from pico_epaper import gtasks

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
WAIT_SECONDS = 300


class SetupError(Exception):
    """可以直接顯示給使用者的錯誤（不含機密）。"""


def read_client(text):
    try:
        client = json.loads(text)["installed"]
        return {"client_id": client["client_id"], "client_secret": client["client_secret"]}
    except (ValueError, KeyError, TypeError):
        raise SetupError("OAuth 用戶端 JSON 不正確：類型必須是「電腦版應用程式」(Desktop app)") from None


def wait_for_code(port, state, announce, wait_seconds=WAIT_SECONDS):
    """開始監聽後呼叫 announce()，等到 state 正確的回應才返回授權碼。"""
    result = {}

    class Handler(BaseHTTPRequestHandler):
        timeout = 10

        def do_GET(self):
            url = urlsplit(self.path)
            query = parse_qs(url.query)
            given = query.get("state", [""])[0]
            if url.path != "/" or not hmac.compare_digest(given.encode(), state.encode()):
                return self.reply(400, "無效的請求")
            if "code" in query:
                result["code"] = query["code"][0]
                return self.reply(200, "已收到授權，請回到 PowerShell 查看結果。這個分頁可以關閉。")
            result["error"] = True
            return self.reply(200, "沒有完成授權，請回到 PowerShell。")

        def reply(self, status, message):
            body = f"<!doctype html><meta charset=utf-8><p>{message}</p>".encode()
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):
            pass   # 預設會印出網址，裡面有授權碼

    with HTTPServer(("127.0.0.1", port), Handler) as server:
        server.timeout = 1
        announce()
        deadline = time.monotonic() + wait_seconds
        while not result and time.monotonic() < deadline:
            server.handle_request()
    if not result:
        raise SetupError("等待登入逾時，請重新執行")
    if "code" not in result:
        raise SetupError("Google 沒有給予授權（可能按了取消，或帳號沒有使用權限）")
    return result["code"]


def exchange(client, code, verifier, redirect_uri):
    """授權碼 → refresh token；並確認使用者真的勾選了 Tasks 權限。"""
    r = requests.post(gtasks.TOKEN_URL, timeout=gtasks.TIMEOUT, allow_redirects=False, data={
        **client, "code": code, "code_verifier": verifier,
        "redirect_uri": redirect_uri, "grant_type": "authorization_code"})
    if r.status_code != 200:
        raise SetupError(f"向 Google 換取授權失敗（HTTP {r.status_code}）")
    data = r.json()
    if gtasks.SCOPE not in data.get("scope", "").split():
        raise SetupError("沒有取得 Tasks 權限，請重新執行，並在授權畫面勾選「查看工作」")
    if not data.get("refresh_token"):
        raise SetupError("Google 沒有提供長期授權，請重新執行")
    return {**client, "refresh_token": data["refresh_token"]}


def save(path, cred):
    """寫成權限 600 的檔案後再替換，不會留下寫到一半的內容。"""
    tmp = f"{path}.{secrets.token_hex(4)}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(cred, f)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def check(cred):
    """實際查詢一次；只回報清單數量，不顯示內容。"""
    try:
        return len(gtasks.Client(gtasks.access_token(cred)).task_lists())
    except gtasks.ApiError as e:
        if e.status == 403:
            raise SetupError("授權已儲存，但 Google 拒絕查詢（HTTP 403）：請確認專案已啟用 Google Tasks API，"
                             "幾分鐘後會自動生效，不用重新授權") from None
        raise SetupError(f"授權已儲存，但測試查詢失敗（{e}）") from None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--file", default=gtasks.DEFAULT_FILE)
    args = ap.parse_args()

    client = read_client(sys.stdin.read())
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(32)
    redirect_uri = f"http://127.0.0.1:{args.port}"
    url = AUTH_URL + "?" + urlencode({
        "client_id": client["client_id"], "redirect_uri": redirect_uri, "response_type": "code",
        "scope": gtasks.SCOPE, "access_type": "offline", "prompt": "consent",
        "state": state, "code_challenge": challenge, "code_challenge_method": "S256"})
    code = wait_for_code(args.port, state, lambda: print("OPEN " + url, flush=True))
    cred = exchange(client, code, verifier, redirect_uri)
    save(args.file, cred)
    print(f"授權完成並已測試：可以讀取 {check(cred)} 個工作清單", flush=True)


if __name__ == "__main__":
    try:
        main()
    except SetupError as e:
        sys.exit(f"錯誤：{e}")
    except Exception as e:
        sys.exit(f"錯誤：{type(e).__name__}")   # 不印訊息與 traceback，可能含機密
