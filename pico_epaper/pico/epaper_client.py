# 定時從 AQDC 主機下載圖片，核對後才刷新電子紙（MicroPython，Pico W）。
#
# 設定檔 /epaper_config.json（含 Wi-Fi 密碼與下載金鑰，不進版控，不要印出來）：
#   ssid, password, host, port, token, interval_minutes（預設 30）, country（預設 TW）,
#   wifi_power_off（預設 true：用完 Wi-Fi 就切斷無線晶片電源）,
#   light_sleep（預設 true：等待時用 lightsleep 省電）,
#   align（預設 true：成功後對齊整點，例如間隔 30 分鐘就在 0 分與 30 分下載；時間取自主機回應的 Date 標頭。
#          主機回應帶 X-Next-Update 時改用主機指定的時間，例如依時段調整更新頻率；false 則一律用固定間隔）
#
# 畫面：開機先顯示 /screens.bin 裡的開機圖，資料下載並核對完成後換成正常頁面。
# 失敗時顯示同一張圖，但上方文字換成目前的問題：開機後還沒成功過 → 第一次失敗就顯示；
# 成功過 → 連續失敗 3 次才顯示（短暫斷線不蓋掉資料）。問題改變或滿 24 小時才重畫。
# 沒有 /screens.bin 就保留原畫面。
#
# 開機圖之後、以及每次嘗試前都至少等 180 秒，符合面板的最短刷新間隔。
import binascii
import hashlib
import json
import os
import socket
import time

CONFIG = '/epaper_config.json'
SCREENS = '/screens.bin'     # 由 waiting_image.py 產生
QUIET_BOOT = '/quiet_boot'   # 有這個檔代表是程式自動重開機，不再顯示開機圖
SIZE = 134400            # 600 x 448，每像素 4 bit
CHUNK = 1200
MIN_WAIT = 180           # 秒
RETRY = (180, 300, 600)  # 連續失敗時的等待秒數，之後都用最後一個
RESET_AFTER = 12         # 連續失敗這麼多次就完整重開機
RESET_AFTER_EPERM = 3    # Wi-Fi 晶片卡住時 connect 會回 EPERM，soft reset 清不掉，較早重開機
WIFI_TIMEOUT = 30        # 秒
SOCKET_TIMEOUT = 15      # 秒（每次讀寫）
DOWNLOAD_TIMEOUT = 60    # 秒（整個下載）
ERROR_AFTER = 3          # 曾經成功過時，連續失敗幾次才顯示問題
REDRAW = 24 * 3600       # 問題畫面沒有改變時的重新整理間隔（秒）
TZ_OFFSET = 8 * 3600     # 台北時間（沒有日光節約時間）

# 問題代碼；順序就是 screens.bin 內的順序，文字在 waiting_image.py 的 MESSAGES
CODES = ('wifi_not_found', 'wifi_password', 'wifi_no_ip', 'wifi_failed', 'wifi_chip',
         'server_down', 'server_auth', 'server_no_image', 'server_error',
         'download', 'config', 'unknown')
LINE = 75                # 每列 600 像素，1 bit
BASE = LINE * 448        # 完整的圖
STRIP = LINE * 88        # 上方文字區


class Trouble(Exception):
    """已知的問題；code 是 CODES 之一。訊息不可以含密碼或金鑰。"""

    def __init__(self, code, detail=''):
        super().__init__(detail)
        self.code = code


def code_of(error):
    if isinstance(error, Trouble):
        return error.code
    if type(error).__name__ == 'PanelError':
        return 'panel'       # 面板本身有問題，無法顯示訊息
    if isinstance(error, (OSError, ValueError)):
        return 'download'    # Wi-Fi 與連線的錯誤已經另外分類，剩下的是下載途中的錯誤
    return 'unknown'


def load_config(path=CONFIG):
    with open(path) as f:
        cfg = json.load(f)
    for key in ('ssid', 'password', 'host', 'port', 'token'):
        if not cfg.get(key):
            raise ValueError('missing config: ' + key)
    for key in ('host', 'token'):
        if '\r' in cfg[key] or '\n' in cfg[key]:
            raise ValueError('bad config: ' + key)
    return cfg


def wifi_on(cfg):
    import network
    import rp2
    rp2.country(cfg.get('country', 'TW'))
    wlan = network.WLAN(network.STA_IF)
    wlan.active(True)
    try:
        wlan.config(pm=0xa11140)   # 關閉省電模式，下載比較穩定
        try:
            wlan.connect(cfg['ssid'], cfg['password'])
        except OSError as e:
            raise Trouble('wifi_chip' if e.args and e.args[0] == 1 else 'wifi_failed', 'connect %s' % e)
        for _ in range(WIFI_TIMEOUT * 10):
            if wlan.status() == 3:
                return wlan
            time.sleep_ms(100)
        # 1 連線中、2 沒拿到 IP、-1 失敗、-2 找不到基地台、-3 密碼錯誤
        st = wlan.status()
        raise Trouble({-2: 'wifi_not_found', -3: 'wifi_password', 2: 'wifi_no_ip'}.get(st, 'wifi_failed'),
                      'Wi-Fi status %d' % st)
    except BaseException:
        wifi_off(wlan, cfg)
        raise


def wifi_off(wlan, cfg):
    """中斷連線；wifi_power_off 時再用 deinit() 切斷無線晶片電源（active(False) 不會斷電）。"""
    try:
        wlan.disconnect()
        wlan.active(False)
    except OSError as e:
        print('Wi-Fi off:', e)
    if cfg.get('wifi_power_off', True):
        try:
            wlan.deinit()
        except Exception as e:   # 舊版 MicroPython 沒有 deinit()
            print('Wi-Fi power off:', type(e).__name__, e)


def pause(cfg, seconds):
    """等待 seconds 秒。light_sleep 時用 lightsleep 省電；
    USB 連著電腦時，新版 MicroPython 會保持 USB 連線，仍可用 Ctrl-C 中斷。
    lightsleep 可能提早返回（例如有中斷），所以依時間重複呼叫；
    幾乎立刻返回時（例如無線晶片還有事件待處理），這一段改用一般的等待，避免空轉。"""
    import machine
    deadline = time.ticks_add(time.ticks_ms(), int(seconds * 1000))
    light = cfg.get('light_sleep', True)
    while True:
        left = time.ticks_diff(deadline, time.ticks_ms())
        if left <= 0:
            return
        if light:
            start = time.ticks_ms()
            machine.lightsleep(min(left, 60000))
            if time.ticks_diff(time.ticks_ms(), start) >= 5:
                continue
        time.sleep_ms(min(left, 1000))


def open_socket(cfg):
    addr = socket.getaddrinfo(cfg['host'], cfg['port'])[0][-1]
    s = socket.socket()
    try:
        s.settimeout(SOCKET_TIMEOUT)
        s.connect(addr)
    except BaseException:
        s.close()
        raise
    return s


def read_headers(s):
    """檢查狀態與大小，回傳 (SHA-256, 主機的台北時間當天第幾秒, 主機指定幾秒後再下載)；後兩項沒給時是 None。"""
    status = s.readline(256).split(None, 2)
    if len(status) < 2:
        raise Trouble('server_error', 'no HTTP status')
    if status[1] != b'200':
        code = {b'401': 'server_auth', b'403': 'server_auth',
                b'503': 'server_no_image'}.get(status[1], 'server_error')
        raise Trouble(code, 'HTTP error')
    headers = {}
    for _ in range(30):
        line = s.readline(256)
        if line in (b'\r\n', b'\n', b''):
            break
        if b':' in line:
            name, value = line.split(b':', 1)
            headers[name.strip().lower()] = value.strip()
    else:
        raise ValueError('too many headers')
    if headers.get(b'content-length') != str(SIZE).encode():
        raise ValueError('unexpected image size')
    digest = headers.get(b'x-sha256', b'').lower()
    if len(digest) != 64:
        raise ValueError('missing X-SHA256')
    return digest, seconds_of_day(headers.get(b'date', b'')), next_seconds(headers.get(b'x-next-update', b''))


def next_seconds(value):
    """X-Next-Update 標頭 → 秒數（1 秒～2 天）；格式不對回傳 None。"""
    try:
        n = int(value.decode())   # MicroPython 的 int() 不收 bytes
    except Exception:
        return None
    return n if 0 < n <= 2 * 86400 else None


def seconds_of_day(date):
    """HTTP Date 標頭（例如 b'Wed, 02 Dec 2026 02:15:05 GMT'）→ 台北時間當天第幾秒；格式不對回傳 None。"""
    try:
        h, m, s = (int(x) for x in date.decode().split()[4].split(':'))
    except Exception:   # 缺欄位、非數字、非 ASCII
        return None
    if not (0 <= h < 24 and 0 <= m < 60 and 0 <= s < 61):
        return None
    return (h * 3600 + m * 60 + s + TZ_OFFSET) % 86400


def download(cfg, epd, connect=open_socket):
    """邊下載邊傳到面板；大小與 SHA-256 都正確才返回，否則拋出例外（還沒刷新）。
    回傳 (主機的台北時間當天第幾秒, 收到時的 ticks_ms, 主機指定幾秒後再下載)；主機時間與指定時間都沒給則為 None。"""
    try:
        s = connect(cfg)
    except OSError as e:
        raise Trouble('server_down', 'connect %s' % e)
    try:
        s.write(('GET /epaper.bin HTTP/1.0\r\nHost: %s\r\nAuthorization: Bearer %s\r\n\r\n'
                 % (cfg['host'], cfg['token'])).encode())
        digest, secs, nxt = read_headers(s)
        clock = None if secs is None and nxt is None else (secs, time.ticks_ms(), nxt)
        epd.begin()
        h = hashlib.sha256()
        buf = memoryview(bytearray(CHUNK))
        started = time.time()
        left = SIZE
        while left:
            n = s.readinto(buf[:min(CHUNK, left)])
            if not n:
                raise OSError('download incomplete, %d bytes left' % left)
            if time.time() - started > DOWNLOAD_TIMEOUT:
                raise OSError('download too slow')
            h.update(buf[:n])
            epd.write(buf[:n])
            left -= n
        if binascii.hexlify(h.digest()) != digest:
            raise ValueError('SHA-256 mismatch')
    finally:
        s.close()
    return clock


def update(cfg, epd, connect=open_socket, wifi=True):
    """下載一次並刷新；面板最後一定進入 sleep，Wi-Fi 在刷新前就關閉。回傳 download() 的主機時間。"""
    try:
        wlan = wifi_on(cfg) if wifi else None
        try:
            clock = download(cfg, epd, connect)
        finally:
            if wlan:
                wifi_off(wlan, cfg)
        print('image OK, refreshing')
        epd.refresh()
    finally:
        epd.sleep()
    return clock


def show_screen(epd, code, path=SCREENS):
    """顯示開機圖（code='start'）或問題畫面；沒有檔案或大小不對就保留原畫面，回傳是否已顯示。"""
    try:
        f = open(path, 'rb')
    except OSError:
        return False
    try:
        if f.seek(0, 2) != BASE + STRIP * len(CODES):
            print('bad screens file')
            return False
        # 1 bit（1 = 白）→ 面板格式：每像素 4 bit，黑 0、白 1
        table = [bytes([(b >> 7 & 1) << 4 | (b >> 6 & 1), (b >> 5 & 1) << 4 | (b >> 4 & 1),
                        (b >> 3 & 1) << 4 | (b >> 2 & 1), (b >> 1 & 1) << 4 | (b & 1)])
                 for b in range(256)]
        line = bytearray(LINE)
        out = bytearray(LINE * 4)

        def send(offset, size):
            f.seek(offset)
            for _ in range(size // LINE):
                f.readinto(line)
                for i in range(LINE):
                    out[i * 4:i * 4 + 4] = table[line[i]]
                epd.write(out)

        try:
            epd.begin()
            if code == 'start':
                send(0, BASE)
            else:
                index = CODES.index(code if code in CODES else 'unknown')
                send(BASE + STRIP * index, STRIP)
                send(STRIP, BASE - STRIP)
            print('showing screen:', code)
            epd.refresh()
        finally:
            epd.sleep()
    finally:
        f.close()
    return True


def try_show(epd, code):
    try:
        return show_screen(epd, code)
    except Exception as e:
        print('screen failed:', type(e).__name__, e)
        return False


def need_screen(code, fails, ever_ok, shown, shown_at, now):
    """失敗後要不要顯示問題畫面。

    shown 是目前的畫面（'start' 或問題代碼）；正常頁面或不確定時為 None。
    """
    if code == 'panel':
        return False
    if shown is None:
        return fails >= (ERROR_AFTER if ever_ok else 1)
    return shown != code or now - shown_at >= REDRAW


def need_reset(fails, code):
    return fails >= (RESET_AFTER_EPERM if code == 'wifi_chip' else RESET_AFTER)


def next_wait(cfg, fails):
    if fails:
        return RETRY[min(fails, len(RETRY)) - 1]
    return max(MIN_WAIT, int(cfg.get('interval_minutes', 30) * 60))


def aligned_wait(cfg, clock):
    """成功後等到下一個時間點。主機有指定（X-Next-Update）就照主機，扣掉下載與刷新花的時間；
    否則對齊間隔：30 分鐘就在每小時的 0 分與 30 分下載（15 分鐘是 0、15、30、45 分）。
    間隔不能整除一天、align 為 false，或主機沒有給時間時，改用固定間隔；至少等 MIN_WAIT。"""
    interval = next_wait(cfg, 0)
    if clock is None or not cfg.get('align', True):
        return interval
    secs, at, nxt = clock
    elapsed = time.ticks_diff(time.ticks_ms(), at) // 1000
    if nxt is not None:
        return max(MIN_WAIT, nxt - elapsed)
    if secs is None or 86400 % interval:
        return interval
    now = secs + elapsed
    wait = interval - now % interval
    while wait < MIN_WAIT:
        wait += interval
    return wait


def quiet_boot():
    """這次是不是程式自動重開機；讀完就清除標記。"""
    try:
        os.remove(QUIET_BOOT)
        return True
    except OSError:
        return False


def auto_reset():
    import machine
    try:
        with open(QUIET_BOOT, 'w') as f:
            f.write('1')
    except OSError as e:
        print('quiet flag:', e)
    machine.reset()


def run():
    from epd5in65f import EPD
    epd = EPD()
    quiet = quiet_boot()
    try:
        cfg = load_config()
    except Exception as e:
        print('config error:', type(e).__name__, e)
        try_show(epd, 'config')
        return
    shown = 'start' if not quiet and try_show(epd, 'start') else None
    shown_at = time.time()
    fails = 0
    ever_ok = False
    wait = MIN_WAIT
    while True:
        # 等待時可以用 Ctrl-C 中斷，回到 REPL（不會重開機）
        print('next update in', wait, 's')
        pause(cfg, wait)
        epd.refreshed = False   # 清掉上一輪的標記；這一輪可能在 Wi-Fi 階段就失敗
        clock = None
        try:
            clock = update(cfg, epd)
            fails = 0
            ever_ok = True
            shown = None
        except Exception as e:
            # 只印例外類型與訊息；這些訊息不含密碼或金鑰
            fails += 1
            code = code_of(e)
            print('update failed (%d):' % fails, code, type(e).__name__, e)
            # 這一輪刷新過就不能馬上再刷新
            if not epd.refreshed and need_screen(code, fails, ever_ok, shown, shown_at, time.time()):
                if try_show(epd, code):
                    shown = code
                    shown_at = time.time()
            if need_reset(fails, code):
                auto_reset()
        wait = next_wait(cfg, fails) if fails else aligned_wait(cfg, clock)
