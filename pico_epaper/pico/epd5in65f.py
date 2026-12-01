# Waveshare Pico-ePaper-5.65（600x448、7 色）驅動，給 MicroPython 使用。
# 初始化參數取自官方 Pico-ePaper-5.65f.py。
# 用法：begin() → write() 共 134400 bytes → refresh()，最後一定要 sleep()。
import time
from machine import Pin, SPI


class PanelError(Exception):
    """面板沒有正常回應（與網路的 OSError 分開）。"""


class EPD:
    def __init__(self):
        # SPI 必須最先建立：SPI(1) 預設把 GP8 當 MISO，而 GP8 是面板的 DC，
        # 之後再把 GP8 設為輸出才會生效（順序相反時面板收不到任何指令）。
        self.spi = SPI(1, baudrate=4000000, sck=Pin(10), mosi=Pin(11))
        self.rst = Pin(12, Pin.OUT, value=1)
        self.dc = Pin(8, Pin.OUT, value=0)
        self.cs = Pin(9, Pin.OUT, value=1)
        self.busy = Pin(13, Pin.IN, Pin.PULL_UP)
        self.powered = False
        self.refreshed = False   # 最近一次 begin() 之後是否開始過刷新

    def write(self, data):
        self.dc(1)
        self.cs(0)
        self.spi.write(data)
        self.cs(1)

    def cmd(self, c, data=b''):
        self.dc(0)
        self.cs(0)
        self.spi.write(bytes([c]))
        self.cs(1)
        if data:
            self.write(data)

    def wait(self, level, timeout_ms, what):
        t = time.ticks_ms()
        while self.busy() != level:
            if time.ticks_diff(time.ticks_ms(), t) > timeout_ms:
                raise PanelError('BUSY timeout: ' + what)
            time.sleep_ms(1)

    def run(self, c, timeout_ms, what):
        # 指令有被執行時，BUSY 會先變 0（忙碌）再變回 1（完成）；沒變 0 代表面板沒收到指令
        t = time.ticks_ms()
        self.cmd(c)
        self.wait(0, 200, what + ' did not start')
        self.wait(1, timeout_ms, what + ' did not finish')
        ms = time.ticks_diff(time.ticks_ms(), t)
        print(what, 'ms', ms)
        return ms

    def begin(self):
        self.refreshed = False
        self.rst(1)
        time.sleep_ms(200)
        self.rst(0)
        time.sleep_ms(1)
        self.rst(1)
        time.sleep_ms(200)
        self.wait(1, 5000, 'reset')
        for c, d in ((0x00, b'\xEF\x08'), (0x01, b'\x37\x00\x23\x23'), (0x03, b'\x00'),
                     (0x06, b'\xC7\xC7\x1D'), (0x30, b'\x3C'), (0x41, b'\x00'),
                     (0x50, b'\x37'), (0x60, b'\x22'), (0x61, b'\x02\x58\x01\xC0'),
                     (0xE3, b'\xAA')):
            self.cmd(c, d)
        time.sleep_ms(100)
        self.cmd(0x50, b'\x37')
        self.cmd(0x61, b'\x02\x58\x01\xC0')
        self.cmd(0x10)   # 接著用 write() 傳送影像

    def refresh(self):
        self.powered = self.refreshed = True
        self.run(0x04, 10000, 'power on')
        if self.run(0x12, 90000, 'refresh') < 5000:
            raise PanelError('refresh finished too quickly')

    def sleep(self):
        """關閉面板電源並進入 sleep；不拋出例外，可以放在 finally。"""
        if self.powered:
            try:
                self.wait(1, 40000, 'idle')   # 刷新途中被中斷時，先等面板完成
                self.run(0x02, 10000, 'power off')
            except PanelError as e:
                print(e)
            self.powered = False
            time.sleep_ms(200)
        self.cmd(0x07, b'\xA5')
        time.sleep_ms(100)
        print('SLEEP')
