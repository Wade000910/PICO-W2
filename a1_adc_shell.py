"""周邊 A 步驟 1：觀察旋鈕 ADC 原始值與百分比。"""
from machine import Pin, ADC
from time import ticks_ms, ticks_diff, sleep_ms
import board_config as C

run_led = Pin(C.RUN_PIN, Pin.OUT, value=0)
pot = ADC(Pin(C.POT_PIN))
began = ticks_ms()
print("sample_ms,raw_u16,set_pct")
while True:
    sampled_at = ticks_ms()
    raw = pot.read_u16()               # API 回傳 0 至 65535
    percent = raw * 100 // 65535       # 整數百分比，不代表 ADC 有 16 位元精度
    print(ticks_diff(sampled_at, began), raw, percent, sep=",")
    sleep_ms(C.SAMPLE_GAP_MS) 

