
import time
from machine import Pin, ADC
import board_config as C
from display_io import make_display
from ultrasonic import Ultrasonic

# ----------------- 1. 硬體周邊初始化 -----------------

oled = make_display()

pot = ADC(Pin(C.POT_PIN))
led = Pin(C.RUN_PIN, Pin.OUT, value=0)
sensor = Ultrasonic(C.TRIG_PIN, C.ECHO_PIN)

# ----------------- 2. 系統狀態與參數 -----------------

STATE_IDLE = "IDLE"
STATE_RUN = "RUN"
STATE_SLOW = "SLOW"
STATE_BLOCKED = "BLOCKED"
STATE_WAIT_DEPART = "WAIT_DEPART"
STATE_FAULT = "FAULT"

state = STATE_IDLE
v_set = 0
v_out = 0
cur_dist = None

fault_counter = 0
dock_start_time = 0
DOCK_DURATION_SEC = 5

led_state = 0
last_blink_time = time.ticks_ms()
last_oled_time = time.ticks_ms()
last_sensor_time = time.ticks_ms()

# ----------------- 3. 中斷旗標與 ISR -----------------

start_requested = False
stop_requested = False

last_start_irq_ms = time.ticks_ms() - 300
last_stop_irq_ms = time.ticks_ms() - 300


def start_isr(pin):
    global start_requested, last_start_irq_ms

    now = time.ticks_ms()

    if time.ticks_diff(now, last_start_irq_ms) > 200:
        start_requested = True
        last_start_irq_ms = now


def stop_isr(pin):
    global stop_requested, v_out, last_stop_irq_ms

    now = time.ticks_ms()

    if time.ticks_diff(now, last_stop_irq_ms) > 200:
        stop_requested = True
        v_out = 0
        led.value(0)
        last_stop_irq_ms = now


btn_start = Pin(C.START_PIN, Pin.IN, Pin.PULL_UP)
btn_stop = Pin(C.STOP_PIN, Pin.IN, Pin.PULL_UP)

btn_start.irq(
    trigger=Pin.IRQ_FALLING,
    handler=start_isr
)

btn_stop.irq(
    trigger=Pin.IRQ_FALLING,
    handler=stop_isr
)

# ----------------- 4. 距離濾波演算法 -----------------

FILTER_SIZE = 5
dist_history = []


def get_filtered_distance():

    # 修正：老師的 distance() 不接受 temp 參數
    raw_d = sensor.distance()

    if raw_d is None:
        return None

    # 排除明顯不合理的距離
    if raw_d < 2 or raw_d > 400:
        return None

    dist_history.append(raw_d)

    if len(dist_history) > FILTER_SIZE:
        dist_history.pop(0)

    sorted_vals = sorted(dist_history)

    return sorted_vals[len(sorted_vals) // 2]


# ----------------- 5. OLED 顯示 -----------------

def update_oled():

    oled.fill(0)

    oled.text("STATE:" + state[:10], 0, 0)

    if cur_dist is None:
        dist_str = "-- cm"
    else:
        dist_str = "%.1f cm" % cur_dist

    oled.text("DIST:" + dist_str, 0, 16)
    oled.text("V_SET:%3d %%" % v_set, 0, 32)
    oled.text("V_OUT:%3d %%" % v_out, 0, 40)

    if state == STATE_BLOCKED:

        elapsed = time.ticks_diff(
            time.ticks_ms(), dock_start_time
        ) // 1000

        rem = max(0, DOCK_DURATION_SEC - elapsed)

        oled.text("DOCK: %ds" % rem, 0, 54)

    elif state == STATE_WAIT_DEPART:
        oled.text("PRESS START", 0, 54)

    elif state == STATE_FAULT:
        oled.text("SENSOR FAULT", 0, 54)

    elif state == STATE_IDLE:
        oled.text("PRESS START", 0, 54)

    oled.show()


print("=== AMR SYSTEM START ===")

# ----------------- 6. 主控迴圈 -----------------

try:
    while True:

        now = time.ticks_ms()

        # ---------------------
        # 讀取中斷旗標
        # ---------------------

        stop_event = stop_requested
        start_event = start_requested

        stop_requested = False
        start_requested = False

        # ---------------------
        # STOP 最高優先權
        # ---------------------

        if stop_event:

            state = STATE_IDLE
            v_out = 0
            led.value(0)
            led_state = 0

            dist_history.clear()
            cur_dist = None
            fault_counter = 0

            start_event = False

            print("EMERGENCY STOP")

        # ---------------------
        # 讀取旋鈕
        # ---------------------

        pot_raw = pot.read_u16()
        v_set = pot_raw * 100 // 65535

        # ---------------------
        # 超音波測距
        # ---------------------

        if time.ticks_diff(
            now, last_sensor_time
        ) >= C.SAMPLE_GAP_MS:

            filtered = get_filtered_distance()
            last_sensor_time = time.ticks_ms()

            if filtered is not None:

                cur_dist = filtered
                fault_counter = 0

            else:

                fault_counter += 1

                # 測距失敗時不沿用舊距離
                cur_dist = None
                dist_history.clear()

                if fault_counter >= 3 and state in (
                    STATE_RUN,
                    STATE_SLOW,
                    STATE_BLOCKED
                ):
                    state = STATE_FAULT

        # ---------------------
        # 狀態機
        # ---------------------

        if state == STATE_IDLE:

            v_out = 0

            if start_event:
                state = STATE_RUN
                v_out = 0
                print("START")

        elif state == STATE_RUN:

            if cur_dist is None:
                v_out = 0

            elif cur_dist < 10:

                state = STATE_BLOCKED
                dock_start_time = time.ticks_ms()
                v_out = 0

                print("DOCKING")

            elif cur_dist <= 30:

                state = STATE_SLOW
                v_out = min(v_set, 30)

                print("SLOW")

            else:
                v_out = v_set

        elif state == STATE_SLOW:

            if cur_dist is None:
                v_out = 0

            elif cur_dist < 10:

                state = STATE_BLOCKED
                dock_start_time = time.ticks_ms()
                v_out = 0

                print("DOCKING")

            elif cur_dist > 32:

                state = STATE_RUN
                v_out = v_set

                print("RUN")

            else:
                v_out = min(v_set, 30)

        elif state == STATE_BLOCKED:

            v_out = 0

            elapsed = time.ticks_diff(
                now, dock_start_time
            )

            if elapsed >= DOCK_DURATION_SEC * 1000:

                state = STATE_WAIT_DEPART
                print("WAIT DEPART")

        elif state == STATE_WAIT_DEPART:

            v_out = 0

            if start_event:

                if cur_dist is not None and cur_dist > 15:

                    state = STATE_RUN
                    v_out = v_set

                    print("DEPART")

                else:
                    print("MOVE OBJECT > 15 CM")

        elif state == STATE_FAULT:

            v_out = 0

            # STOP 可返回 IDLE
            # 再按 START 重新執行

        # ---------------------
        # LED 閃爍控制
        # ---------------------

        if v_out == 0:

            led.value(0)
            led_state = 0

        else:

            interval = int(500 - v_out * 4.5)

            if time.ticks_diff(
                now, last_blink_time
            ) >= interval:

                led_state = 1 - led_state
                led.value(led_state)

                last_blink_time = now

        # ---------------------
        # OLED 更新
        # ---------------------

        if time.ticks_diff(
            now, last_oled_time
        ) >= 150:

            update_oled()
            last_oled_time = time.ticks_ms()

        time.sleep_ms(2)

finally:
    led.value(0)
    btn_start.irq(handler=None)
    btn_stop.irq(handler=None)
