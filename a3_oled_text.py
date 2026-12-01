"""周邊 A 步驟 3：固定文字，確認驅動與解析度。"""
from machine import Pin
import board_config as C
from display_io import make_display
run_led = Pin(C.RUN_PIN, Pin.OUT, value=0)
oled = make_display()
oled.fill(0)                          # 清除記憶體中的畫面
oled.text("I4820 LAB A", 0, 0)
oled.text("OLED READY", 0, 16)         # 預設字型以英文和數字示範
oled.show()                           # 將畫面傳送到顯示器

