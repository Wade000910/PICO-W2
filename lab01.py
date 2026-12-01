from machine import Pin
import time

# 設定按鈕（接 GND：放開為 1，按下為 0）
start_pin = Pin(14, Pin.IN, Pin.PULL_UP)
stop_pin = Pin(13, Pin.IN, Pin.PULL_UP)

# 設定運轉 LED
run_led = Pin(15, Pin.OUT, value=0)

# 系統狀態：'IDLE', 'RUN', 'STOP'
state = "IDLE"

# 記錄按鍵前一次狀態（用於邊緣偵測）
last_start_val = 1

# 記錄 RUN 狀態的開始時間
run_start_time = 0

print("系統啟動，狀態：IDLE，輸出關閉")

while True:
    # 讀取目前按鈕狀態（0 代表按下，1 代表放開）
    start_pressed = (start_pin.value() == 0)
    stop_pressed = (stop_pin.value() == 0)
    
    # 偵測 START 是否為「剛按下去的瞬間」（Edge Trigger）
    start_edge = (start_pin.value() == 0 and last_start_val == 1)
    last_start_val = start_pin.value()

    # 1. 條件判定：STOP 優先原則
    # 只要在任何狀態下按了 STOP，或同時按 START 與 STOP，立即進入 STOP 狀態並鎖定
    if stop_pressed:
        if state != "STOP":
            state = "STOP"
            run_led.value(0)
            print("狀態：STOP（輸出關閉，系統鎖定）")

    # 2. 當前各狀態行為處理
    if state == "IDLE":
        run_led.value(0)
        # 只有在剛按下的瞬間啟動（避免按住不放重複觸發）
        if start_edge and not stop_pressed:
            state = "RUN"
            run_led.value(1)
            run_start_time = time.ticks_ms()
            print("狀態：RUN（輸出開啟）")

    elif state == "RUN":
        # 檢查運轉是否已達 5 秒（5000 毫秒）
        elapsed = time.ticks_diff(time.ticks_ms(), run_start_time)
        if elapsed >= 5000:
            state = "IDLE"
            run_led.value(0)
            print("運轉完成，狀態：IDLE（輸出關閉）")

    elif state == "STOP":
        # 處於 STOP 鎖定狀態：即使放開 STOP 再按 START 也不動作，維持關閉
        run_led.value(0)

    time.sleep_ms(20)  # 20ms 輪詢間隔兼具防彈跳（Debounce）效果