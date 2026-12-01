from machine import Pin, ADC
from time import ticks_ms, ticks_diff, sleep_ms
import board_config as C
from display_io import make_display

# -------------------------
# 硬體初始化
# -------------------------

oled = make_display()

pot = ADC(Pin(C.POT_PIN))

# 一顆按鈕切換 RUN / STOP
button = Pin(C.START_PIN, Pin.IN, Pin.PULL_UP)

# RUN LED
run_led = Pin(C.RUN_PIN, Pin.OUT, value=0)

# -------------------------
# 初始狀態
# -------------------------

state = "STOP"

# 按鈕前一次狀態
last_button = 1

# LED 閃爍計時
last_blink = ticks_ms()

# LED 目前亮暗
led_state = 0


while True:

    # =========================
    # 1. 讀取旋鈕
    # =========================

    raw = pot.read_u16()

    # 0 ~ 65535 → 0 ~ 100 %
    percent = raw * 100 // 65535

    # 0 ~ 100 % → 0 ~ 2000 RPM
    rpm = percent * 20

    # =========================
    # 2. 按鈕切換 RUN / STOP
    # =========================

    button_now = button.value()

    # 只抓「剛按下」的瞬間
    button_edge = (last_button == 1 and button_now == 0)

    if button_edge:

        if state == "STOP":
            state = "RUN"

        else:
            state = "STOP"

    last_button = button_now

    # =========================
    # 3. 決定 LED 閃爍速度
    # =========================

    if state == "STOP" or percent == 0:

        # STOP 或 0% 時不閃
        run_led.value(0)
        led_state = 0

    else:

        # 題目只說慢 / 中 / 快 / 最快
        # 以下毫秒數可依老師要求修改

        if percent <= 25:
            blink_gap = 800

        elif percent <= 50:
            blink_gap = 500

        elif percent <= 75:
            blink_gap = 300

        else:
            blink_gap = 150

        # 非阻塞式閃爍
        now = ticks_ms()

        if ticks_diff(now, last_blink) >= blink_gap:

            led_state = 1 - led_state
            run_led.value(led_state)

            last_blink = now

    # =========================
    # 4. OLED
    # =========================

    oled.fill(0)

    oled.text("AMR CONTROL", 0, 0)

    oled.text(
        "STATE : {}".format(state),
        0,
        16
    )

    oled.text(
        "SPEED : {} %".format(percent),
        0,
        32
    )

    oled.text(
        "RPM   : {}".format(rpm),
        0,
        48
    )

    oled.show()

    # =========================
    # 5. Shell
    # =========================

    print(
        "STATE =", state,
        "SPEED =", percent,
        "%",
        "RPM =", rpm
    )

    sleep_ms(20)