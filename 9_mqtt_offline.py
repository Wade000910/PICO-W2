# ======================================================
# LAB：MQTT 環境監測 + 換氣控制 + 斷線暫存補傳
# Pico 2 W + DHT11 + LED（模擬換氣馬達），需搭配 simple.py
#
# 測試情境對照：
# 1. MQTT 正常收到 DHT11 資料
#    -> 每 5 秒讀取 DHT11，發布溫度、濕度、風扇狀態
# 2. 由 MQTT 控制換氣馬達啟動/關閉（LED 模擬）
#    -> 訂閱 cmd 主題：b"ON" LED 亮、b"OFF" LED 熄滅
# 3. 網路斷線 -> 自動恢復連線
#    -> 主迴圈偵測 Wi-Fi / MQTT 中斷，每 10 秒自動重連
# 4. 斷線期間的數據存在 Pico 2 本地端
#    -> 寫入 Pico 快閃記憶體 offline.csv（斷電也不會消失）
# 5. 恢復連線時，將斷線期間資料平均後上傳
#    -> 讀取 offline.csv 計算平均，上傳後刪除檔案
#
# 接線：DHT11 DATA -> GP4，外接 LED -> GP15（另同步板載 LED）
# ======================================================

import network
import time
import os
import dht
from machine import Pin
from simple import MQTTClient

# ============
# 網路設定（請自行填入，勿公開）
# ============

ssid = "YOUR_WIFI_SSID"
password = "YOUR_WIFI_PASSWORD"

# ============
# MQTT 設定
# ============

MQTT_BROKER = "mqttgo.io"
CLIENT_ID = "MQTTGO-YOUR_ID-lab2"          # 每台 Pico 改不同 ID

TOPIC_TEMP = b"TTUhome/YOUR_ID/temp"       # 發布：溫度
TOPIC_HUM = b"TTUhome/YOUR_ID/hum"         # 發布：濕度
TOPIC_FAN = b"TTUhome/YOUR_ID/fan"         # 發布：風扇狀態 1/0
TOPIC_OFFLINE = b"TTUhome/YOUR_ID/offline" # 發布：斷線平均補傳說明
TOPIC_CMD = b"TTUhome/YOUR_ID/cmd"         # 訂閱：ON / OFF 指令

# ============
# 系統參數
# ============

DHT_PIN = 4
FAN_PIN = 15

SAMPLE_MS = 5000        # 每 5 秒讀取並發布一次
WIFI_RETRY_MS = 10000   # Wi-Fi 斷線時每 10 秒重新連線
MQTT_RETRY_MS = 3000    # Wi-Fi 已恢復時，每 3 秒嘗試連 MQTT

# DHT11 合法範圍
TEMP_MIN, TEMP_MAX = 0, 50
HUM_MIN, HUM_MAX = 20, 90

# 本地暫存檔（Pico 快閃記憶體）
OFFLINE_FILE = "offline.csv"
OFFLINE_MAX = 720       # 最多存 720 筆（5 秒一筆約 1 小時），避免塞滿空間

# ============
# 硬體初始化
# ============

sensor = dht.DHT11(Pin(DHT_PIN))

fan_led = Pin(FAN_PIN, Pin.OUT, value=0)
board_led = Pin("LED", Pin.OUT)
board_led.off()

wlan = network.WLAN(network.STA_IF)
wlan.active(True)

# ============
# 狀態變數
# ============

client = None
online = False          # True = Wi-Fi 與 MQTT 都正常
fan_on = False
fan_report = False      # 風扇狀態改變後，需要回報到 MQTT

sample_count = 0
fail_count = 0


# ============
# 風扇（LED）控制
# ============

def set_fan(on):
    global fan_on, fan_report
    fan_on = on
    fan_led.value(1 if on else 0)
    board_led.value(1 if on else 0)
    fan_report = True
    print("換氣馬達：", "啟動 (LED 亮)" if on else "關閉 (LED 熄滅)")


# ============
# MQTT 回呼函式
# ============

def mqtt_callback(topic, msg):
    print("\n====== 收到 MQTT 訊息 ======")
    print("主題：", topic.decode())
    print("內容：", msg)

    cmd = msg.strip().upper()

    if cmd == b"ON":
        set_fan(True)
    elif cmd == b"OFF":
        set_fan(False)
    else:
        print("未知指令，忽略")


# ============
# 本地暫存
# ============

def count_offline():
    # 開機時檢查是否有上次留下的暫存（例如斷電前沒傳完）
    try:
        with open(OFFLINE_FILE) as f:
            return sum(1 for line in f if line.strip())
    except OSError:
        return 0


offline_count = count_offline()


def save_offline(t, h):
    global offline_count

    if offline_count >= OFFLINE_MAX:
        print("本地暫存已滿 ({} 筆)，此筆不儲存".format(OFFLINE_MAX))
        return

    with open(OFFLINE_FILE, "a") as f:
        f.write("{},{}\n".format(t, h))

    offline_count += 1
    print("離線中 -> 存入本地：T={} H={}（暫存 {} 筆）".format(
        t, h, offline_count))


def upload_offline_avg():
    # 恢復連線後：讀取暫存 -> 計算平均 -> 上傳 -> 刪除檔案
    global offline_count

    if offline_count == 0:
        return

    sum_t = 0
    sum_h = 0
    n = 0

    with open(OFFLINE_FILE) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            t, h = line.split(",")
            sum_t += float(t)
            sum_h += float(h)
            n += 1

    if n == 0:
        os.remove(OFFLINE_FILE)
        offline_count = 0
        return

    avg_t = sum_t / n
    avg_h = sum_h / n

    print("\n====== 斷線資料平均補傳 ======")
    print("暫存筆數：", n)
    print("平均溫度：{:.1f} C".format(avg_t))
    print("平均濕度：{:.1f} %".format(avg_h))

    # 上傳失敗會丟出 OSError，檔案保留，下次連線再傳
    client.publish(TOPIC_TEMP, "{:.1f}".format(avg_t))
    client.publish(TOPIC_HUM, "{:.1f}".format(avg_h))
    client.publish(
        TOPIC_OFFLINE,
        "offline n={} avg_t={:.1f} avg_h={:.1f}".format(n, avg_t, avg_h)
    )

    os.remove(OFFLINE_FILE)
    offline_count = 0
    print("補傳完成，本地暫存已清除")


# ============
# 連線管理
# ============

def close_client():
    try:
        client.sock.close()
    except Exception:
        pass


def go_offline(reason):
    global online
    if online:
        print("\n!!!!!! 網路斷線：{} !!!!!!".format(reason))
        print("開始將資料存在 Pico 本地端，並自動嘗試重連")
    online = False
    close_client()


def connect_wifi_start():
    # 非阻塞：只發出連線要求，結果在主迴圈檢查
    if wlan.status() == network.STAT_CONNECTING:
        return
    print("Wi-Fi 連線中...")
    try:
        wlan.disconnect()
    except Exception:
        pass
    wlan.connect(ssid, password)


def connect_mqtt():
    global client, online, fan_report

    print("Wi-Fi 已連線，IP：", wlan.ifconfig()[0])
    print("MQTT 連線中...")

    try:
        client = MQTTClient(CLIENT_ID, MQTT_BROKER, keepalive=60)
        client.set_callback(mqtt_callback)
        client.connect()
        client.subscribe(TOPIC_CMD)

        online = True
        print("MQTT 連線成功！訂閱主題：", TOPIC_CMD)

        # 恢復連線：先補傳斷線期間的平均值
        upload_offline_avg()

        # 回報目前風扇狀態
        fan_report = True

    except Exception as e:
        print("MQTT 連線失敗：", e)
        go_offline("MQTT 連線失敗")


# ============
# DHT11 讀取
# ============

def read_dht():
    global sample_count, fail_count

    try:
        sensor.measure()
        t = sensor.temperature()
        h = sensor.humidity()
    except OSError as e:
        fail_count += 1
        print("DHT11 讀取失敗：", e, "（失敗 {} 次）".format(fail_count))
        return None, None

    if not (TEMP_MIN <= t <= TEMP_MAX and HUM_MIN <= h <= HUM_MAX):
        fail_count += 1
        print("DHT11 數值不合法：T={} H={}".format(t, h))
        return None, None

    sample_count += 1
    return t, h


# ============
# 主程式開始
# ============

print("===================================")
print("MQTT 環境監測 + 斷線暫存補傳")
print("===================================")
print("本地暫存：", offline_count, "筆")

now = time.ticks_ms()
last_sample = now
last_wifi_try = now
last_mqtt_try = time.ticks_add(now, -MQTT_RETRY_MS)

connect_wifi_start()

try:
    while True:
        now = time.ticks_ms()

        # ---------- 連線管理 ----------
        if online:
            if not wlan.isconnected():
                go_offline("Wi-Fi 中斷")
            else:
                try:
                    # 非阻塞處理訂閱訊息
                    client.check_msg()

                    if fan_report:
                        client.publish(TOPIC_FAN, "1" if fan_on else "0")
                        fan_report = False

                except OSError as e:
                    go_offline("MQTT 錯誤 {}".format(e))

        else:
            if wlan.isconnected():
                if time.ticks_diff(now, last_mqtt_try) >= MQTT_RETRY_MS:
                    last_mqtt_try = now
                    connect_mqtt()

            elif time.ticks_diff(now, last_wifi_try) >= WIFI_RETRY_MS:
                last_wifi_try = now
                connect_wifi_start()

        # ---------- 每 5 秒量測 ----------
        if time.ticks_diff(now, last_sample) >= SAMPLE_MS:
            last_sample = now

            t, h = read_dht()

            if t is not None:
                if online:
                    try:
                        client.publish(TOPIC_TEMP, str(t))
                        client.publish(TOPIC_HUM, str(h))
                        client.publish(TOPIC_FAN, "1" if fan_on else "0")
                        print("已傳送：T={}C H={}% FAN={}".format(
                            t, h, "ON" if fan_on else "OFF"))
                    except OSError as e:
                        go_offline("發布失敗 {}".format(e))
                        save_offline(t, h)
                else:
                    save_offline(t, h)

        time.sleep_ms(100)

finally:
    fan_led.off()
    board_led.off()
    close_client()
    print("程式結束")
