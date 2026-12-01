"""周邊 A 完整程式：旋鈕輸入與 OLED 顯示，不進行馬達控制。"""
from machine import Pin, ADC
from time import ticks_ms, ticks_diff, sleep_ms
import board_config as C
from display_io import make_display

run_led = Pin(C.RUN_PIN, Pin.OUT, value=0)
pot = ADC(Pin(C.POT_PIN))
oled = make_display()
began = ticks_ms()
print("sample_ms,raw_u16,set_pct")
while True:
    sampled_at = ticks_ms()
    raw = pot.read_u16()
    percent = raw * 100 // 65535
    oled.fill(0)
    oled.text("KNOB MONITOR", 0, 0)
    oled.text("ADC: {}".format(raw), 0, 16)
    oled.text("SET: {}%".format(percent), 0, 32)
    oled.text("OUT: OFF", 0, 48)
    oled.show()
    print(ticks_diff(sampled_at, began), raw, percent, sep=",")
    sleep_ms(C.SAMPLE_GAP_MS)

                        