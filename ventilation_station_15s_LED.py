
# ======================================================
# LAB：無人值守的環境監測與換氣紀錄系統
# Pico 2 W + DHT11 + OLED + LED + ThingSpeak
#
# 功能：
# 1. DHT11 溫濕度量測
# 2. 資料合法性檢查
# 3. 中位數過濾 (Median Filter)
# 4. 移動平均 (Moving Average)
# 5. 旋鈕設定換氣門檻
# 6. LED 模擬換氣扇
# 7. OLED 顯示系統狀態
# 8. ThingSpeak 自動上傳
# 9. Shell 顯示完整處理結果
#
# 採樣間隔：2000 ms
# 過濾視窗：最近 5 筆有效資料
# 溫度驗證：0~50 C
# 濕度驗證：20~90 %RH
# 上傳間隔：15000 ms
#
# 失敗處理：
# - 無效資料不納入過濾
# - 失敗時保留最後的有效數據
# - 連續失敗 3 次進入 FAULT 並關閉模擬風扇
# - 故障時僅上傳 Field 3=0，不上傳舊溫濕度
# - Wi-Fi 失敗不停止本地監測
# ======================================================

import time
import dht
import network
from machine import Pin, ADC

try:
    import requests
except ImportError:
    import urequests as requests

import board_config as C
from display_io import make_display


# ======================================================
# 1. ThingSpeak 與 Wi-Fi 設定
# ======================================================

SSID = "YOUR_WIFI_SSID"
PASSWORD = "YOUR_WIFI_PASSWORD"
WRITE_API_KEY = "YOUR_THINGSPEAK_WRITE_API_KEY"


# ======================================================
# 2. 系統參數
# ======================================================

# DHT11 採樣間隔至少 2 秒
SAMPLE_MS = 2000

# 最近 5 筆有效資料
WINDOW_SIZE = 5

# DHT11 合法數值範圍
TEMP_MIN_VALID = 0
TEMP_MAX_VALID = 50

HUM_MIN_VALID = 20
HUM_MAX_VALID = 90

# 旋鈕換氣門檻 20~40 C
LIMIT_MIN = 20
LIMIT_MAX = 40

# 回差 1 C，避免臨界溫度反覆開關
HYSTERESIS = 1

# 連續 3 次失敗判定感測故障
FAULT_LIMIT = 3

# ThingSpeak 每 15 秒嘗試上傳一次（成功受網路和平台限制影響）
UPLOAD_MS = 15000

# OLED 顯示設定
PAGE_MS = 3000
DISPLAY_MS = 200

# Wi-Fi 重連間隔
WIFI_RETRY_MS = 30000


# ======================================================
# 3. 硬體初始化
# ======================================================

# DHT11 DATA：GP4
sensor = dht.DHT11(Pin(C.DHT_PIN))

# OLED SSD1306
oled = make_display()

# 旋鈕 GP26
pot = ADC(Pin(C.POT_PIN))

# START 按鈕 GP14
start_btn = Pin(
    C.START_PIN,
    Pin.IN,
    Pin.PULL_UP
)

# LED GP15，模擬換氣扇
fan_led = Pin(
    C.RUN_PIN,
    Pin.OUT,
    value=0
)

# Pico 2 W 板載 LED 也同步顯示換氣狀態；方便辨識 LED 是否真的 ON
# GP15 外接 LED 的接法需為高電位點亮（GP15 -> 限流電阻 -> LED -> GND）
board_led = Pin("LED", Pin.OUT)
board_led.off()

# Pico 2 W 無線網路
wlan = network.WLAN(network.STA_IF)
wlan.active(True)


# ======================================================
# 4. 系統變數
# ======================================================

temp_history = []
hum_history = []

raw_temp = None
raw_hum = None

median_temp = None
median_hum = None

average_temp = None
average_hum = None

success_count = 0
fail_count = 0
consecutive_fail = 0

last_valid_ms = None

# 換氣狀態
fan_on = False
fan_limit = 30
preview_limit = 30

# WAIT / NORMAL / VENT / FAULT
system_state = "WAIT"

# 上傳相關
last_entry_id = 0
upload_count = 0
upload_fail_count = 0
last_uploaded_sample_ms = None

# OLED 頁面
page = 0

# 按鈕防彈跳
last_start = 1

now = time.ticks_ms()

last_button_ms = time.ticks_add(now, -300)
last_sample_ms = now
last_upload_ms = now
last_page_ms = now
last_display_ms = now
last_wifi_retry_ms = time.ticks_add(
    now, -WIFI_RETRY_MS
)


# ======================================================
# 5. 資料合法性檢查
# ======================================================

def validate(temp, hum):
    """
    只有合法數據才進入過濾視窗。

    DHT11 溫度：0~50 C
    DHT11 濕度：20~90 %RH

    注意：量測範圍內的突波仍可能通過驗證，
    因此還需要中位數過濾。
    """

    if not isinstance(temp, (int, float)):
        return False, "TEMP TYPE ERROR"

    if not isinstance(hum, (int, float)):
        return False, "HUM TYPE ERROR"

    # 避免 NaN 進入後續處理
    if temp != temp or hum != hum:
        return False, "NAN ERROR"

    if temp < TEMP_MIN_VALID:
        return False, "TEMP TOO LOW"

    if temp > TEMP_MAX_VALID:
        return False, "TEMP TOO HIGH"

    if hum < HUM_MIN_VALID:
        return False, "HUM TOO LOW"

    if hum > HUM_MAX_VALID:
        return False, "HUM TOO HIGH"

    return True, "PASS"


# ======================================================
# 6. 中位數過濾
# ======================================================

def median_filter(data):
    """
    中位數過濾：
    將最近 5 筆有效數據排序，取中間值。

    優點：
    對單次異常突波較不敏感。
    """

    if len(data) == 0:
        return None

    values = sorted(data)

    n = len(values)
    middle = n // 2

    if n % 2 == 1:
        return values[middle]

    return (
        values[middle - 1] +
        values[middle]
    ) / 2


# ======================================================
# 7. 移動平均
# ======================================================

def moving_average(data):
    """
    移動平均：
    最近 5 筆有效數據的算術平均。

    優點：
    能平滑一般量測變動。

    缺點：
    單次突波可能影響平均結果。
    """

    if len(data) == 0:
        return None

    return sum(data) / len(data)


# ======================================================
# 8. 更新過濾視窗
# ======================================================

def add_sample(history, value):

    history.append(value)

    # 最多保留最近 5 筆
    if len(history) > WINDOW_SIZE:
        history.pop(0)


# ======================================================
# 9. 旋鈕溫度門檻
# ======================================================

def read_pot():

    value = pot.read_u16()

    return (
        LIMIT_MIN +
        value * (LIMIT_MAX - LIMIT_MIN) // 65535
    )


# ======================================================
# 10. 換氣扇控制
# ======================================================

def update_fan():
    global fan_on, system_state

    # 尚未取得有效資料
    if median_temp is None:

        fan_on = False
        system_state = "WAIT"

    # 連續 3 次失敗
    elif consecutive_fail >= FAULT_LIMIT:

        fan_on = False
        system_state = "FAULT"

    else:

        # 採用中位數過濾後的溫度判斷
        # 溫度 >= 設定門檻，啟動換氣
        if not fan_on:
            if median_temp >= fan_limit:
                fan_on = True

        # 風扇啟動後，低於門檻 1 C 才關閉
        else:
            if median_temp < fan_limit - HYSTERESIS:
                fan_on = False

        if fan_on:
            system_state = "VENT"
        else:
            system_state = "NORMAL"

    # 換氣 ON：GP15 外接 LED 與 Pico 板載 LED 同時亮
    # 換氣 OFF / FAULT / WAIT：兩顆 LED 都熄滅
    led_value = 1 if fan_on else 0
    fan_led.value(led_value)
    board_led.value(led_value)
    print("FAN CONTROL: {} | GP15={} | ONBOARD={}".format(
        "ON" if fan_on else "OFF", fan_led.value(), board_led.value()
    ))


# ======================================================
# 11. START 按鈕確認換氣門檻
# ======================================================

def check_button(now):
    global last_start
    global last_button_ms
    global fan_limit

    current = start_btn.value()

    # 偵測按下瞬間
    if last_start == 1 and current == 0:

        if time.ticks_diff(
            now, last_button_ms
        ) > 200:

            fan_limit = preview_limit

            last_button_ms = now

            print("\n=== FAN LIMIT SET ===")
            print("New limit:", fan_limit, "C")

            update_fan()

            print("Fan:",
                  "ON" if fan_on else "OFF")

    last_start = current


# ======================================================
# 12. DHT11 採樣與處理
# ======================================================

def read_sensor():
    global raw_temp, raw_hum
    global median_temp, median_hum
    global average_temp, average_hum
    global success_count, fail_count
    global consecutive_fail, last_valid_ms

    print("\n========== DHT11 ==========")

    try:
        sensor.measure()

        raw_temp = sensor.temperature()
        raw_hum = sensor.humidity()

        print(
            "RAW: Temp={}C Hum={}%".format(
                raw_temp, raw_hum
            )
        )

    except OSError as e:

        fail_count += 1
        consecutive_fail += 1

        print("VALIDATION: READ_ERROR")
        print("ERROR:", e)

        print(
            "FAIL:", fail_count,
            "CONSEC:", consecutive_fail
        )

        update_fan()
        return

    # 合法性檢查
    valid, reason = validate(raw_temp, raw_hum)

    print("VALIDATION:", reason)

    if not valid:

        fail_count += 1
        consecutive_fail += 1

        print(
            "FAIL:", fail_count,
            "CONSEC:", consecutive_fail
        )

        update_fan()
        return

    # 通過驗證
    success_count += 1
    consecutive_fail = 0
    last_valid_ms = time.ticks_ms()

    # 更新資料視窗
    add_sample(temp_history, raw_temp)
    add_sample(hum_history, raw_hum)

    # 中位數
    median_temp = median_filter(temp_history)
    median_hum = median_filter(hum_history)

    # 移動平均
    average_temp = moving_average(temp_history)
    average_hum = moving_average(hum_history)

    # Shell 顯示過濾後數值
    print(
        "MEDIAN: Temp={:.1f}C Hum={:.1f}%".format(
            median_temp, median_hum
        )
    )

    print(
        "AVERAGE: Temp={:.1f}C Hum={:.1f}%".format(
            average_temp, average_hum
        )
    )

    print(
        "DIFFERENCE: Temp={:.1f}C Hum={:.1f}%".format(
            abs(median_temp - average_temp),
            abs(median_hum - average_hum)
        )
    )

    print("WINDOW:", len(temp_history))
    print("SUCCESS:", success_count)
    print("FAIL:", fail_count)

    # 使用中位數更新風扇狀態
    update_fan()

    print(
        "FAN:",
        "ON" if fan_on else "OFF",
        "LIMIT:", fan_limit
    )

    print("STATE:", system_state)


# ======================================================
# 13. Wi-Fi 連線
# ======================================================

def connect_wifi():

    if wlan.isconnected():
        print("Wi-Fi already connected, IP:", wlan.ifconfig()[0])
        return True

    print("\n=== WIFI CONNECTING ===")

    try:
        wlan.connect(SSID, PASSWORD)

        # 最多等待約 15 秒
        for i in range(15):

            if wlan.isconnected():

                print("Wi-Fi connected")
                print("IP:", wlan.ifconfig()[0])

                return True

            time.sleep_ms(1000)

    except Exception as e:
        print("Wi-Fi ERROR:", e)

    print("Wi-Fi connection failed")
    return False


# ======================================================
# 14. ThingSpeak 上傳
# ======================================================

def upload_data():
    global last_entry_id, upload_count
    global upload_fail_count
    global last_uploaded_sample_ms

    print("\n[15s UPLOAD CHECK]")
    # 無有效資料時先不傳
    if last_valid_ms is None:
        print("UPLOAD SKIP: NO VALID DATA")
        return

    # 故障時不再上傳舊溫濕度
    fault = (system_state == "FAULT")

    # 非故障時，只允許新鮮的有效資料
    if not fault:

        if time.ticks_diff(
            time.ticks_ms(), last_valid_ms
        ) > 6000:
            print("UPLOAD SKIP: STALE DATA")
            return

    # 檢查網路狀態
    if not wlan.isconnected():
        print("UPLOAD SKIP: WIFI OFFLINE")
        return

    # Field 3：
    # 1 = 換氣 ON
    # 0 = 換氣 OFF
    fan_value = 1 if fan_on else 0

    if fault:
        # 故障只更新風扇關閉狀態
        # 不把舊數值當成新量測上傳
        url = (
            "https://api.thingspeak.com/update"
            "?api_key={}&field3=0"
        ).format(WRITE_API_KEY)

    else:
        # Field 1：中位數溫度
        # Field 2：中位數濕度
        # Field 3：風扇狀態
        url = (
            "https://api.thingspeak.com/update"
            "?api_key={}&field1={:.1f}"
            "&field2={:.1f}&field3={}"
        ).format(
            WRITE_API_KEY,
            median_temp,
            median_hum,
            fan_value
        )

    print("\n======= THINGSPEAK =======")

    if fault:
        print("UPLOAD: FAULT FAN=0")
    else:
        print(
            "UPLOAD: T={:.1f} H={:.1f} FAN={}".format(
                median_temp,
                median_hum,
                fan_value
            )
        )

    response = None

    try:
        response = requests.get(
            url,
            timeout=10
        )

        http_code = response.status_code
        entry_text = response.text.strip()

        print("HTTP:", http_code)
        print("Entry ID:", entry_text)

        # HTTP 200 且 Entry ID > 0 才算成功
        if http_code == 200:

            try:
                entry_id = int(entry_text)
            except ValueError:
                entry_id = 0

            if entry_id > 0:

                last_entry_id = entry_id
                upload_count += 1

                if not fault:
                    last_uploaded_sample_ms = last_valid_ms

                print("UPLOAD SUCCESS")

            else:
                upload_fail_count += 1
                print("UPLOAD REJECTED")

        else:
            upload_fail_count += 1
            print("UPLOAD HTTP ERROR")

    except Exception as e:

        upload_fail_count += 1
        print("UPLOAD FAILED:", e)

    finally:
        if response is not None:
            response.close()


# ======================================================
# 15. OLED 第一頁：環境與換氣
# ======================================================

def show_page1():

    oled.text("VENT STATION 1/2", 0, 0)

    if median_temp is None:

        oled.text("TEMP: -- C", 0, 12)
        oled.text("HUM : -- %", 0, 22)

    else:

        oled.text(
            "TEMP:{:.1f}C".format(median_temp),
            0, 12
        )

        oled.text(
            "HUM :{:.1f}%".format(median_hum),
            0, 22
        )

    oled.text(
        "FAN:" + ("ON" if fan_on else "OFF"),
        0, 34
    )

    oled.text("STATE:" + system_state, 0, 44)

    oled.text(
        "SET:{} LIM:{}".format(
            preview_limit,
            fan_limit
        ),
        0, 54
    )


# ======================================================
# 16. OLED 第二頁：系統統計
# ======================================================

def show_page2():

    oled.text("SYSTEM INFO 2/2", 0, 0)

    oled.text(
        "SUCCESS:{}".format(success_count),
        0, 12
    )

    oled.text(
        "FAILED:{}".format(fail_count),
        0, 22
    )

    oled.text(
        "UPLOAD:{}".format(upload_count),
        0, 32
    )

    oled.text(
        "WIFI:" + (
            "OK" if wlan.isconnected() else "OFF"
        ),
        0, 44
    )

    oled.text(
        "FAN:" + ("ON" if fan_on else "OFF"),
        0, 54
    )


# ======================================================
# 17. OLED 更新
# ======================================================

def update_oled():

    oled.fill(0)

    if page == 0:
        show_page1()

    else:
        show_page2()

    oled.show()


# ======================================================
# 18. 主程式
# ======================================================

print("===================================")
print("UNATTENDED VENTILATION SYSTEM")
print("===================================")

print("DHT PIN:", C.DHT_PIN)
print("SAMPLE INTERVAL:", SAMPLE_MS)
print("FILTER WINDOW:", WINDOW_SIZE)
print("UPLOAD INTERVAL:", UPLOAD_MS)

try:

    # 啟動時嘗試連接 Wi-Fi
    connect_wifi()

    print("\nSYSTEM START")

    while True:

        now = time.ticks_ms()

        # 旋鈕預覽設定值
        preview_limit = read_pot()

        # START 確認設定值
        check_button(now)

        # 每 2 秒量測一次
        if time.ticks_diff(
            now, last_sample_ms
        ) >= SAMPLE_MS:

            last_sample_ms = now
            read_sensor()

        # OLED 每 3 秒切換頁面
        if time.ticks_diff(
            now, last_page_ms
        ) >= PAGE_MS:

            page = 1 - page
            last_page_ms = now

        # OLED 每 200 ms 更新
        if time.ticks_diff(
            now, last_display_ms
        ) >= DISPLAY_MS:

            update_oled()
            last_display_ms = now

        # Wi-Fi 斷線定期重連
        if not wlan.isconnected():

            if time.ticks_diff(
                now, last_wifi_retry_ms
            ) >= WIFI_RETRY_MS:

                last_wifi_retry_ms = now
                connect_wifi()

        # 每 15 秒嘗試 ThingSpeak 上傳
        if time.ticks_diff(
            now, last_upload_ms
        ) >= UPLOAD_MS:

            last_upload_ms = now
            upload_data()

        # 避免主迴圈空轉
        time.sleep_ms(50)

finally:

    # 停止時關閉模擬換氣扇
    fan_led.value(0)
    board_led.value(0)
    print("SYSTEM STOPPED")

