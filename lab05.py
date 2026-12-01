
# ==================================================
# LAB：環境監測站
# 功能：資料更新、異常警示與感測故障管理
# 硬體：Pico 2 W + DHT11 + OLED + 旋鈕 + 按鈕 + LED
# ==================================================

import time
import dht
from machine import Pin, ADC
import board_config as C
from display_io import make_display


# ==================================================
# 1. 老師提供的 DHT11 共用讀取類別
#    使用韌體內建 dht，不自行處理微秒時序
# ==================================================

class DHTSensor:
    def __init__(self, pin, interval_ms=2000):
        if interval_ms < 2000:
            raise ValueError("本 LAB 的 DHT11 量測間隔至少 2000 ms")

        self.device = dht.DHT11(Pin(pin))
        self.interval_ms = interval_ms
        self.last_attempt = time.ticks_ms()
        self.attempted = False
        self.status = "WARMUP"

    def read(self):
        now = time.ticks_ms()

        # 尚未到量測時間，不進行讀取
        if time.ticks_diff(now, self.last_attempt) < self.interval_ms:
            self.status = "WAIT" if self.attempted else "WARMUP"
            return None

        self.last_attempt = now
        self.attempted = True

        try:
            # 更新溫度與相對濕度
            self.device.measure()
            temperature = self.device.temperature()
            humidity = self.device.humidity()

        except OSError:
            # 感測器通訊或檢查碼錯誤
            self.status = "READ_ERROR"
            return None

        self.status = "OK"

        return {
            "temp_c": temperature,
            "humidity_rh": humidity,
            "sample_ms": time.ticks_ms()
        }


# ==================================================
# 2. 硬體初始化
# ==================================================

# OLED 顯示器
oled = make_display()

# DHT11 DATA 接 GP4
sensor = DHTSensor(C.DHT_PIN, interval_ms=2000)

# 旋鈕 ADC
pot = ADC(Pin(C.POT_PIN))

# START：確認警戒溫度
# STOP：確認警報，停止高溫警報 LED
btn_start = Pin(C.START_PIN, Pin.IN, Pin.PULL_UP)
btn_stop = Pin(C.STOP_PIN, Pin.IN, Pin.PULL_UP)

# LED 警示燈
led = Pin(C.RUN_PIN, Pin.OUT, value=0)


# ==================================================
# 3. 系統參數
# ==================================================

# OLED 每 3 秒切換一次頁面
PAGE_INTERVAL_MS = 3000

# OLED 每 200 毫秒刷新
OLED_INTERVAL_MS = 200

# 連續 3 次失敗，判定感測器故障
FAULT_LIMIT = 3

# 旋鈕可設定的警戒溫度範圍
TEMP_MIN = 20
TEMP_MAX = 40


# ==================================================
# 4. 系統變數
# ==================================================

# 最後一次成功取得的環境資料
temperature = None
humidity = None
last_success_ms = None

# 量測統計
success_count = 0
fail_count = 0
consecutive_fail = 0

# 歷史最高值
max_temperature = None
max_humidity = None

# 預設警戒溫度 30°C
temp_limit = 30

# 旋鈕目前預覽的設定值
temp_preview = 30

# 系統狀態
# WAIT：尚無有效資料
# NORMAL：正常
# ALARM：溫度超標
# FAULT：感測器故障
state = "WAIT"

# 是否已確認高溫警報
alarm_ack = False

# OLED 頁碼：0 環境資料，1 運作統計
page = 0

last_page_ms = time.ticks_ms()
last_oled_ms = time.ticks_ms()
last_led_ms = time.ticks_ms()

# 按鈕前次狀態與防彈跳時間
last_start = 1
last_stop = 1
last_start_press_ms = time.ticks_ms() - 300
last_stop_press_ms = time.ticks_ms() - 300


# ==================================================
# 5. 旋鈕讀取
# ==================================================

def read_pot_temperature():
    # 將 ADC 0～65535 轉換為 20～40°C
    raw = pot.read_u16()

    return TEMP_MIN + raw * (TEMP_MAX - TEMP_MIN) // 65535


# ==================================================
# 6. 計算資料年齡
# ==================================================

def get_data_age(now):
    # 資料年齡：
    # 從最後一次成功取得資料到目前經過的秒數

    if last_success_ms is None:
        return None

    return time.ticks_diff(now, last_success_ms) / 1000


# ==================================================
# 7. 判斷系統狀態
# ==================================================

def update_state():
    global state, alarm_ack

    # 感測器故障優先於高溫警報
    if consecutive_fail >= FAULT_LIMIT:
        state = "FAULT"

    # 尚未取得有效資料
    elif temperature is None:
        state = "WAIT"

    # 溫度超過設定警戒值
    elif temperature > temp_limit:
        state = "ALARM"

    else:
        state = "NORMAL"

        # 恢復正常後重設警報確認
        alarm_ack = False


# ==================================================
# 8. DHT11 感測器讀取與統計
# ==================================================

def update_sensor():
    global temperature, humidity, last_success_ms
    global success_count, fail_count, consecutive_fail
    global max_temperature, max_humidity

    # 老師的 read() 至少每 2 秒才真正量測一次
    data = sensor.read()

    if data is not None:

        # 成功取得新資料
        temperature = data["temp_c"]
        humidity = data["humidity_rh"]
        last_success_ms = data["sample_ms"]

        # 累計成功次數
        success_count += 1

        # 成功後連續失敗歸零
        consecutive_fail = 0

        # 更新最高溫度
        if max_temperature is None or temperature > max_temperature:
            max_temperature = temperature

        # 更新最高濕度
        if max_humidity is None or humidity > max_humidity:
            max_humidity = humidity

        print(
            "OK",
            "TEMP:", temperature,
            "HUM:", humidity,
            "SUCCESS:", success_count
        )

    elif sensor.status == "READ_ERROR":

        # 只有真正讀取失敗才增加計數
        # WARMUP / WAIT 不算失敗
        fail_count += 1
        consecutive_fail += 1

        # 不清除最後一次成功的資料
        print(
            "READ_ERROR",
            "FAIL:", fail_count,
            "CONSEC:", consecutive_fail
        )

    update_state()


# ==================================================
# 9. START / STOP 按鈕
# ==================================================

def check_buttons(now):
    global last_start, last_stop
    global last_start_press_ms, last_stop_press_ms
    global temp_limit, alarm_ack

    start_value = btn_start.value()
    stop_value = btn_stop.value()

    # START：確認旋鈕目前的警戒溫度
    if last_start == 1 and start_value == 0:

        if time.ticks_diff(now, last_start_press_ms) > 200:
            temp_limit = temp_preview
            alarm_ack = False
            last_start_press_ms = now

            print("TEMP LIMIT SET:", temp_limit, "C")

            update_state()

    # STOP：確認警報
    # 不會取消超溫或感測器故障狀態
    if last_stop == 1 and stop_value == 0:

        if time.ticks_diff(now, last_stop_press_ms) > 200:
            alarm_ack = True
            last_stop_press_ms = now

            print("ALARM ACKNOWLEDGED")

    last_start = start_value
    last_stop = stop_value


# ==================================================
# 10. LED 異常警示
# ==================================================

def update_led(now):
    global last_led_ms

    # 感測器故障：快速閃爍
    if state == "FAULT":
        interval = 150

    # 高溫警報：慢速閃爍
    elif state == "ALARM" and not alarm_ack:
        interval = 400

    else:
        # 正常或已確認高溫警報時熄滅
        led.value(0)
        return

    if time.ticks_diff(now, last_led_ms) >= interval:
        led.value(1 - led.value())
        last_led_ms = now


# ==================================================
# 11. OLED 第一頁：環境資料
# ==================================================

def show_environment(now):
    age = get_data_age(now)

    oled.text("ENV MONITOR 1/2", 0, 0)

    # 溫度與濕度
    if temperature is None:
        oled.text("TEMP: -- C", 0, 12)
        oled.text("HUM : -- %", 0, 22)
    else:
        oled.text("TEMP: %d C" % temperature, 0, 12)
        oled.text("HUM : %d %%" % humidity, 0, 22)

    # 系統狀態
    oled.text("STATE:" + state, 0, 34)

    # 資料年齡
    if age is None:
        oled.text("AGE : -- s", 0, 44)
    else:
        oled.text("AGE : %.1f s" % age, 0, 44)

    # SET：旋鈕預覽值
    # LIM：已確認的警戒溫度
    oled.text(
        "SET:%d LIM:%d" % (temp_preview, temp_limit),
        0, 54
    )


# ==================================================
# 12. OLED 第二頁：運作統計
# ==================================================

def show_statistics():

    oled.text("SYSTEM STATS 2/2", 0, 0)

    # 累計成功次數
    oled.text("SUCCESS:%d" % success_count, 0, 12)

    # 累計失敗次數
    oled.text("FAILED :%d" % fail_count, 0, 22)

    # 連續失敗次數
    oled.text("CONSEC :%d" % consecutive_fail, 0, 32)

    # 最高溫度
    if max_temperature is None:
        oled.text("MAX T: -- C", 0, 44)
    else:
        oled.text("MAX T:%d C" % max_temperature, 0, 44)

    # 最高濕度
    if max_humidity is None:
        oled.text("MAX H: -- %%", 0, 54)
    else:
        oled.text("MAX H:%d %%" % max_humidity, 0, 54)


# ==================================================
# 13. OLED 更新
# ==================================================

def update_oled(now):

    # 清除上一頁畫面
    oled.fill(0)

    if page == 0:
        show_environment(now)
    else:
        show_statistics()

    # 將畫面送到 OLED
    oled.show()


# ==================================================
# 14. 主程式
# ==================================================

print("=== ENVIRONMENT STATION START ===")
print("DHT PIN:", C.DHT_PIN)

try:
    while True:

        now = time.ticks_ms()

        # 讀取旋鈕設定值
        temp_preview = read_pot_temperature()

        # 檢查 START / STOP 按鈕
        check_buttons(now)

        # 讀取 DHT11 並更新統計
        update_sensor()

        # 每 3 秒自動切換 OLED 頁面
        if time.ticks_diff(now, last_page_ms) >= PAGE_INTERVAL_MS:
            page = 1 - page
            last_page_ms = now

        # 更新 LED 警報
        update_led(now)

        # 每 200 ms 更新 OLED
        if time.ticks_diff(now, last_oled_ms) >= OLED_INTERVAL_MS:
            update_oled(now)
            last_oled_ms = now

        # 降低 CPU 空轉
        time.sleep_ms(50)

finally:
    # 程式停止時關閉 LED
    led.value(0)


