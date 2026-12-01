from machine import Pin, ADC
from time import sleep_ms
import board_config as C
from display_io import make_display

# OLED
oled = make_display()

# 旋鈕
pot = ADC(Pin(C.POT_PIN))

# 按鈕
btn_big = Pin(C.START_PIN, Pin.IN, Pin.PULL_UP)
btn_small = Pin(C.STOP_PIN, Pin.IN, Pin.PULL_UP)

# 初始方塊邊長
size = 16

# 記錄前一次按鈕狀態
last_big = 1
last_small = 1

while True:

    # -------------------------
    # 讀取旋鈕
    # -------------------------
    raw = pot.read_u16()

    # -------------------------
    # 讀取按鈕
    # -------------------------
    big_now = btn_big.value()
    small_now = btn_small.value()

    # 偵測「剛按下」
    big_edge = (last_big == 1 and big_now == 0)
    small_edge = (last_small == 1 and small_now == 0)

    # 兩顆同時按下不調整
    if not (big_now == 0 and small_now == 0):

        if big_edge:
            size += 4
            if size > 40:
                size = 40

        elif small_edge:
            size -= 4
            if size < 8:
                size = 8

    last_big = big_now
    last_small = small_now

    # -------------------------
    # 計算位置
    # -------------------------

    # 方塊不能超出右邊
    max_x = 128 - size

    # ADC 0~65535 對應 x 0~max_x
    x = raw * max_x // 65535

    # 垂直置中
    y = (64 - size) // 2

    # -------------------------
    # OLED 更新
    # -------------------------

    # 每次先清除
    oled.fill(0)

    # 再畫新的實心方塊
    oled.fill_rect(x, y, size, size, 1)

    # 傳到 OLED
    oled.show()

    # -------------------------
    # Shell 顯示
    # -------------------------
    print("x =", x, "y =", y, "size =", size)

    sleep_ms(20)