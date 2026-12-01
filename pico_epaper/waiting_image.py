"""把低解析度的黑白線稿修復成電子紙的開機圖，並產生各種問題畫面（600x448，純黑白）。

在專案根目錄執行：
python -m pico_epaper.waiting_image 原圖 預覽資料夾 screens.bin --title 窩不知道 [--title-bottom 0.18]

做法：高倍率放大 → 平滑 → 二值化（去掉壓縮雜訊與鋸齒）→ 移除零星小點。
細小的文字放大也救不回來，所以上方文字區改用重新繪製的文字；問題畫面只換這一區。
screens.bin（1 bit，1 = 白）= 完整的開機圖 + 每個問題的文字區，順序同 epaper_client.CODES。
"""
import argparse
import os
from collections import deque

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from pico_epaper.render import BLACK, DEFAULTS, H, PALETTE, W, WHITE

SCALE = 8         # 先放大到這個倍率再處理
STRIP_ROWS = 88   # 上方文字區的高度，與 epaper_client.STRIP 相同

# 問題代碼 → (問題, 處理提示)；順序必須與 pico/epaper_client.py 的 CODES 相同
MESSAGES = {
    "wifi_not_found": ("找不到 Wi-Fi", "請確認路由器有開 2.4 GHz，而且 Wi-Fi 名稱正確"),
    "wifi_password": ("Wi-Fi 密碼錯誤", "請用 install-pico.ps1 -Ssid 重新設定"),
    "wifi_no_ip": ("連上 Wi-Fi，但拿不到 IP", "請檢查路由器的 DHCP 設定，或重開路由器"),
    "wifi_failed": ("Wi-Fi 連線失敗", "訊號可能太弱，請把 Pico 移近路由器；稍後會重試"),
    "wifi_chip": ("Wi-Fi 晶片沒有回應", "會自動重開機；一直出現時請重新插電"),
    "server_down": ("連不到樹莓派", "請確認 rpi4-4g 已開機、IP 沒有改變"),
    "server_auth": ("樹莓派拒絕連線", "金鑰或允許的網段不符，請重新執行安裝腳本"),
    "server_no_image": ("樹莓派還沒有新圖片", "查資料或畫圖失敗，請看 AQDC_epaper 的紀錄"),
    "server_error": ("樹莓派回應異常", "請看 AQDC_epaper 服務的紀錄"),
    "download": ("圖片下載失敗", "下載中斷或核對不符，稍後會重試"),
    "config": ("Pico 設定檔有問題", "請重新執行 install-pico.ps1"),
    "unknown": ("發生未預期的錯誤", "請接上 USB 查看 Pico 的訊息"),
}


def remove_specks(img, min_pixels):
    """移除面積小於 min_pixels 的黑色孤立區塊（8 方向相連）。"""
    w, h = img.size
    px = bytearray(img.tobytes())
    seen = bytearray(w * h)
    for start in range(w * h):
        if px[start] or seen[start]:
            continue
        seen[start] = 1
        blob, queue = [start], deque([start])
        while queue:
            p = queue.popleft()
            x, y = p % w, p // w
            for ny in range(max(0, y - 1), min(h, y + 2)):
                for nx in range(max(0, x - 1), min(w, x + 2)):
                    q = ny * w + nx
                    if not seen[q] and not px[q]:
                        seen[q] = 1
                        blob.append(q)
                        queue.append(q)
        if len(blob) < min_pixels:
            for p in blob:
                px[p] = 255
    return Image.frombytes("L", (w, h), bytes(px))


def clean(src, size, threshold, blur, min_pixels):
    """灰階線稿 → 指定大小的純黑白影像（0 / 255）。"""
    big = src.resize((src.width * SCALE, src.height * SCALE), Image.Resampling.LANCZOS)
    big = big.filter(ImageFilter.GaussianBlur(blur * SCALE))
    big = big.point(lambda v: 0 if v < threshold else 255)
    out = big.resize(size, Image.Resampling.BOX).point(lambda v: 0 if v < 128 else 255)
    return remove_specks(out, min_pixels)


def load_gray(path):
    img = Image.open(path).convert("RGBA")
    base = Image.new("RGBA", img.size, "white")   # 透明的地方當成白色
    base.alpha_composite(img)
    return base.convert("L")


def title_font(size):
    font = ImageFont.truetype(DEFAULTS["font_file"], size)
    font.set_variation_by_axes([DEFAULTS["number_font_weight"]])
    return font


def fit_font(text, size, max_w):
    while size > 10 and title_font(size).getlength(text) > max_w:
        size -= 1
    return title_font(size)


def build(path, title, title_bottom, threshold=168, blur=0.4, min_pixels=12):
    """開機圖：修復後的線稿，加上重新繪製的 title（沿用原文字的位置與寬度）。"""
    src = load_gray(path)
    k = min(W / src.width, H / src.height)
    size = (round(src.width * k), round(src.height * k))
    art = clean(src, size, threshold, blur, min_pixels)
    x0, y0 = (W - size[0]) // 2, (H - size[1]) // 2

    img = Image.new("P", (W, H), WHITE)
    img.putpalette(PALETTE)
    img.paste(BLACK, (x0, y0), art.point(lambda v: 255 - v).convert("1"))
    d = ImageDraw.Draw(img)
    d.fontmode = "1"
    d.rectangle((0, 0, W, y0 + round(size[1] * title_bottom)), fill=WHITE)
    if img.crop((0, 0, W, STRIP_ROWS)).getextrema() != (WHITE, WHITE):
        raise ValueError(f"線稿延伸到上方 {STRIP_ROWS} 列的文字區，換文字時會被切掉")

    region = src.crop((0, 0, src.width, round(src.height * title_bottom)))
    box = region.point(lambda v: 255 if v < 128 else 0).getbbox()
    if not box:
        raise ValueError("上方找不到文字，請調整 --title-bottom")
    font = fit_font(title, 80, (box[2] - box[0]) * k)
    center = (round(x0 + (box[0] + box[2]) / 2 * k), round(y0 + (box[1] + box[3]) / 2 * k))
    d.text(center, title, fill=BLACK, font=font, anchor="mm")
    return img


def with_message(base, title, hint):
    """把開機圖上方的文字換成問題與處理提示。"""
    img = base.copy()
    d = ImageDraw.Draw(img)
    d.fontmode = "1"
    d.rectangle((0, 0, W, STRIP_ROWS - 1), fill=WHITE)
    d.text((W // 2, 28), title, fill=BLACK, font=fit_font(title, 40, W - 24), anchor="mm")
    d.text((W // 2, 69), hint, fill=BLACK, font=fit_font(hint, 22, W - 24), anchor="mm")
    return img


def one_bit(img):
    """調色盤影像（只有黑白）→ 每像素 1 bit，1 = 白，最左邊在最高位元。"""
    px = img.tobytes()
    if img.width % 8 or not set(px) <= {BLACK, WHITE}:
        raise ValueError("寬度必須是 8 的倍數，而且只能有黑白兩色")
    out = bytearray(len(px) // 8)
    for i, v in enumerate(px):
        if v == WHITE:
            out[i >> 3] |= 0x80 >> (i & 7)
    return bytes(out)


def main():
    ap = argparse.ArgumentParser(description="修復黑白線稿，做成電子紙的開機圖與問題畫面")
    ap.add_argument("source")
    ap.add_argument("preview_dir")
    ap.add_argument("bin")
    ap.add_argument("--title", required=True, help="重新繪製的上方文字")
    ap.add_argument("--title-bottom", type=float, default=0.18, help="原圖文字區下緣，占高度的比例")
    ap.add_argument("--threshold", type=int, default=168, help="越大線條越粗（0~255）")
    ap.add_argument("--blur", type=float, default=0.4, help="平滑程度，單位是原圖像素")
    ap.add_argument("--min-pixels", type=int, default=12, help="小於這個面積的黑點視為雜訊")
    a = ap.parse_args()
    base = build(a.source, a.title, a.title_bottom, a.threshold, a.blur, a.min_pixels)
    os.makedirs(a.preview_dir, exist_ok=True)
    base.save(os.path.join(a.preview_dir, "start.png"))
    body = one_bit(base)
    for code, (title, hint) in MESSAGES.items():
        img = with_message(base, title, hint)
        img.save(os.path.join(a.preview_dir, code + ".png"))
        body += one_bit(img.crop((0, 0, W, STRIP_ROWS)))
    with open(a.bin, "wb") as f:
        f.write(body)


if __name__ == "__main__":
    main()
