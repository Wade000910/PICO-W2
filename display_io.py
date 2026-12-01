"""OLED 初始化：沿用共用腳位，使用 SoftI2C。"""

from machine import Pin, SoftI2C
from time import sleep_ms
from ssd1306 import SSD1306_I2C
import board_config as C


def make_display():
    # 等待 OLED 供電穩定
    sleep_ms(200)

    # 使用共用腳位：SDA = GP0、SCL = GP1
    i2c = SoftI2C(
        sda=Pin(C.OLED_SDA),
        scl=Pin(C.OLED_SCL),
        freq=C.I2C_FREQ,
        timeout=100_000
    )

    # 顯示有回應的 I2C 位址
    devices = i2c.scan()
    print("I2C:", [hex(addr) for addr in devices])

    # 確認設定的 OLED 位址存在
    if C.OLED_ADDR not in devices:
        raise OSError("找不到 OLED，請檢查接線與位址設定")

    # 建立並初始化顯示器
    oled = SSD1306_I2C(
        C.OLED_WIDTH,
        C.OLED_HEIGHT,
        i2c,
        addr=C.OLED_ADDR
    )

    return oled