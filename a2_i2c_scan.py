"""周邊 A 步驟 2：確認 OLED 在 I2C 匯流排上有回應。"""
from machine import Pin, I2C
import board_config as C
run_led = Pin(C.RUN_PIN, Pin.OUT, value=0)
bus = I2C(C.I2C_ID, sda=Pin(C.OLED_SDA),
          scl=Pin(C.OLED_SCL), freq=C.I2C_FREQ)
addresses = bus.scan()
print("I2C addresses:", [hex(a) for a in addresses])
print("Configured OLED:", hex(C.OLED_ADDR))

