"""電子紙圖片服務：定時畫好圖，只提供 GET /epaper.bin 給 Pico W 下載。

在專案根目錄執行：python -u -m pico_epaper.server（設定檔 setting/AQDC-epaper.json）

- 只綁設定的區網位址，不接受 0.0.0.0；來源必須在 allowed_network 內，
  並帶 `Authorization: Bearer <token>`。
- 回傳 134400 bytes（600x448，每像素 4 bit）與 X-SHA256，Pico 核對後才刷新。
- 每 render_minutes 分鐘在對齊時間點的前 2 分鐘畫圖（Pico 在 :00、:30 等時間點下載）；回應帶 Date 標頭讓 Pico 對時。
- 設定 update_hours（例如 [0, 3, 6, 7, 8, 9, 12, 15, 18, 21]）時，回應帶 X-Next-Update（秒），
  Pico 依此在下一個整點下載；沒設定則由 Pico 依自己的間隔（預設 30 分鐘）。
- 查資料或畫圖失敗時沿用上一張；超過 max_age_minutes 就回 503，讓 Pico 保留原畫面。
- HTTP 沒有加密，只能在家裡的區網使用，不要在路由器上轉發這個埠。
"""
import hashlib
import hmac
import ipaddress
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from loguru import logger

from common import load_setting
from pico_epaper.agenda import collect_agenda
from pico_epaper.render import pack, render
from pico_epaper.today import DataError, collect

PATH = "/epaper.bin"
MIN_TOKEN_LENGTH = 32
BIND_RETRY_SECONDS = 30
FAIL_RETRY_SECONDS = 60
RENDER_LEAD_SECONDS = 120   # 在對齊的時間點（例如 :00、:10）前 2 分鐘畫好，Pico 對齊下載時拿到剛畫好的圖
NEXT_MIN_SECONDS = 180      # 面板兩次刷新至少間隔 180 秒；下一個整點更近就改用再下一個


def check_config(cfg):
    """驗證並補上預設值；設定有問題就拋出 ValueError，不啟動服務。"""
    cfg = {"port": 8095, "render_minutes": 10, "max_age_minutes": 90, "render": {}, **cfg}
    host = ipaddress.ip_address(cfg["host"])
    if host.is_unspecified:
        raise ValueError("host 不可以是 0.0.0.0 / ::，請填家裡區網的 IP")
    network = ipaddress.ip_network(cfg["allowed_network"])
    if not network.is_private:
        raise ValueError("allowed_network 必須是私有網段")
    if len(cfg["token"]) < MIN_TOKEN_LENGTH or not cfg["token"].isascii():
        raise ValueError(f"token 至少要 {MIN_TOKEN_LENGTH} 個 ASCII 字元")
    cfg["allowed_network"] = network
    hours = cfg.get("update_hours")
    if hours is not None:
        if (not isinstance(hours, list) or not hours or len(set(hours)) != len(hours)
                or not all(type(h) is int and 0 <= h <= 23 for h in hours)):
            raise ValueError("update_hours 必須是不重複的整點（0～23）清單")
        cfg["update_hours"] = sorted(hours)
    return cfg


def next_update_seconds(hours, now):
    """距離下一個要更新的整點幾秒。now 是本地時間的 epoch 秒；不到 NEXT_MIN_SECONDS 就用再下一個。"""
    sod = int(now) % 86400
    delays = [(h * 3600 - sod) % 86400 for h in hours]
    return min(d if d >= NEXT_MIN_SECONDS else d + 86400 for d in delays)


class ImageStore:
    """最新一張圖；畫圖的執行緒寫入，HTTP 執行緒讀取。"""

    def __init__(self, max_age_seconds):
        self.max_age = max_age_seconds
        self._lock = threading.Lock()
        self._item = None

    def set(self, body):
        item = (body, hashlib.sha256(body).hexdigest(), time.monotonic())
        with self._lock:
            self._item = item

    def get(self):
        """回傳 (內容, sha256)；沒有圖或太舊則為 None。"""
        with self._lock:
            item = self._item
        if item is None or time.monotonic() - item[2] > self.max_age:
            return None
        return item[:2]


def make_handler(cfg, store):
    expected = ("Bearer " + cfg["token"]).encode()

    class Handler(BaseHTTPRequestHandler):
        server_version = "AQDC-epaper"
        sys_version = ""
        timeout = 30   # 秒；避免沒傳完請求或下載太慢的連線一直占用執行緒

        def reply(self, status, body=b"", headers=()):
            self.send_response(status)
            for name, value in headers:
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if ipaddress.ip_address(self.client_address[0]) not in cfg["allowed_network"]:
                return self.reply(403)
            given = self.headers.get("Authorization", "").encode("utf-8", "replace")
            if not hmac.compare_digest(given, expected):
                return self.reply(401)
            if self.path != PATH:
                return self.reply(404)
            item = store.get()
            if item is None:
                return self.reply(503)
            body, digest = item
            headers = [("Content-Type", "application/octet-stream"), ("X-SHA256", digest)]
            if cfg.get("update_hours"):
                now = time.time()
                local = now + time.localtime(now).tm_gmtoff
                headers.append(("X-Next-Update", str(next_update_seconds(cfg["update_hours"], local))))
            self.reply(200, body, headers)

        def log_message(self, fmt, *args):
            # 只記來源、方法與結果；不記標頭，token 不會進 log
            logger.info(f"{self.client_address[0]} {fmt % args}")

    return Handler


def render_once(cfg, store):
    """畫一張新圖；失敗時保留上一張並回傳 False。"""
    try:
        data = {**collect(), "agenda": collect_agenda(cfg)}
        store.set(pack(render(data, cfg["render"])))
        logger.success("已更新圖片")
        return True
    except DataError as e:
        logger.error(f"{e}")
    except Exception as e:
        # 不印訊息與 traceback：內容可能含連線資訊、行事曆網址或行程
        logger.error(f"更新圖片失敗：{type(e).__name__}")
    return False


def next_render_delay(minutes, now):
    """距離下一次畫圖的秒數。now 是本地時間的 epoch 秒；在每 minutes 分鐘的時間點前 RENDER_LEAD_SECONDS 秒畫
    （10 分鐘 → :08、:18 … :58）。不到 60 秒就跳到再下一次；minutes 不能整除一天時改用固定間隔。"""
    period = minutes * 60
    if 86400 % period:
        return period
    delay = period - (now + RENDER_LEAD_SECONDS) % period
    return delay + period if delay < 60 else delay


def render_loop(cfg, store):
    while True:
        ok = render_once(cfg, store)
        now = time.time()
        local = now + time.localtime(now).tm_gmtoff
        time.sleep(next_render_delay(cfg["render_minutes"], local) if ok else FAIL_RETRY_SECONDS)


def main():
    cfg = check_config(load_setting("AQDC-epaper.json"))
    store = ImageStore(cfg["max_age_minutes"] * 60)
    threading.Thread(target=render_loop, args=(cfg, store), daemon=True).start()
    handler = make_handler(cfg, store)
    while True:
        try:
            server = ThreadingHTTPServer((cfg["host"], cfg["port"]), handler)
            break
        except OSError as e:
            # 開機時網路可能還沒拿到 IP
            logger.warning(f"無法綁定 {cfg['host']}:{cfg['port']}（{e}），{BIND_RETRY_SECONDS} 秒後重試")
            time.sleep(BIND_RETRY_SECONDS)
    logger.info(f"圖片服務：http://{cfg['host']}:{cfg['port']}{PATH}，只允許 {cfg['allowed_network']}")
    server.serve_forever()


if __name__ == "__main__":
    main()
