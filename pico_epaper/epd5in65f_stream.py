# 經 USB 更新時在 Pico 的 RAM 執行（不寫入 flash）。
# show-today.ps1 會把 pico/epd5in65f.py 接在這段前面一起送出，所以直接使用 EPD。
# 每列 600 像素 = 300 bytes，以 400 字元 base64 由 USB 傳入，每列回覆 "."；
# SHA-256 核對正確才刷新，最後一定讓面板進入 sleep。
import sys
from ubinascii import a2b_base64, hexlify
from uhashlib import sha256

epd = EPD()  # noqa: F821
try:
    epd.begin()
    h = sha256()
    print('READY')
    for _ in range(448):
        row = a2b_base64(sys.stdin.buffer.read(400))
        h.update(row)
        epd.write(row)
        sys.stdout.write('.')
    digest = sys.stdin.buffer.read(64)
    if hexlify(h.digest()) != digest:
        raise ValueError('SHA-256 mismatch, not refreshing')
    print('\nSHA OK')
    epd.refresh()
    print('DONE')
finally:
    epd.sleep()
