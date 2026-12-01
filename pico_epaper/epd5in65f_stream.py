# 在 Pico 的 RAM 執行（不寫入 flash）。初始化參數取自 Waveshare 官方 Pico-ePaper-5.65f.py。
# 每列 600 像素 = 300 bytes，以 400 字元 base64 由 USB 傳入，每列回覆 "."；
# SHA-256 核對正確才刷新，最後一定讓面板進入 sleep。
import sys, time
from machine import Pin, SPI
from ubinascii import a2b_base64, hexlify
from uhashlib import sha256

# SPI 必須最先建立：SPI(1) 預設把 GP8 當 MISO，而 GP8 是面板的 DC，
# 之後再把 GP8 設為輸出才會生效（順序相反時面板收不到任何指令）。
spi = SPI(1, baudrate=4000000, sck=Pin(10), mosi=Pin(11))
rst = Pin(12, Pin.OUT, value=1)
dc = Pin(8, Pin.OUT, value=0)
cs = Pin(9, Pin.OUT, value=1)
busy = Pin(13, Pin.IN, Pin.PULL_UP)


def raw(data):
    dc(1); cs(0); spi.write(data); cs(1)


def cmd(c, data=b''):
    dc(0); cs(0); spi.write(bytes([c])); cs(1)
    if data:
        raw(data)


def wait(level, timeout_ms, what):
    t = time.ticks_ms()
    while busy() != level:
        if time.ticks_diff(time.ticks_ms(), t) > timeout_ms:
            raise OSError('BUSY timeout: ' + what)
        time.sleep_ms(1)


def run(c, timeout_ms, what):
    # 指令有被執行時，BUSY 會先變 0（忙碌）再變回 1（完成）；沒變 0 代表面板沒收到指令
    t = time.ticks_ms()
    cmd(c)
    wait(0, 200, what + ' did not start')
    wait(1, timeout_ms, what + ' did not finish')
    ms = time.ticks_diff(time.ticks_ms(), t)
    print(what, 'ms', ms)
    return ms


def init():
    rst(1); time.sleep_ms(200); rst(0); time.sleep_ms(1); rst(1); time.sleep_ms(200)
    wait(1, 5000, 'reset')
    for c, d in ((0x00, b'\xEF\x08'), (0x01, b'\x37\x00\x23\x23'), (0x03, b'\x00'),
                 (0x06, b'\xC7\xC7\x1D'), (0x30, b'\x3C'), (0x41, b'\x00'),
                 (0x50, b'\x37'), (0x60, b'\x22'), (0x61, b'\x02\x58\x01\xC0'),
                 (0xE3, b'\xAA')):
        cmd(c, d)
    time.sleep_ms(100)
    cmd(0x50, b'\x37')


powered = False
try:
    init()
    cmd(0x61, b'\x02\x58\x01\xC0')
    cmd(0x10)
    h = sha256()
    print('READY')
    for _ in range(448):
        row = a2b_base64(sys.stdin.buffer.read(400))
        h.update(row)
        raw(row)
        sys.stdout.write('.')
    digest = sys.stdin.buffer.read(64)
    if hexlify(h.digest()) != digest:
        raise ValueError('SHA-256 mismatch, not refreshing')
    print('\nSHA OK')
    powered = True
    run(0x04, 10000, 'power on')
    if run(0x12, 90000, 'refresh') < 5000:
        raise OSError('refresh finished too quickly')
    print('DONE')
finally:
    if powered:
        try:
            run(0x02, 10000, 'power off')
        except OSError as e:
            print(e)
        time.sleep_ms(200)
    cmd(0x07, b'\xA5')
    time.sleep_ms(100)
    print('SLEEP')
