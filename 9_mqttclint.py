# ======================================================
# 實作1：Pico 2 W MQTT 發布與訂閱控制
# 依老師範本 mqtt-00.py 修改，需搭配同目錄的 simple.py
#
# 發布：每 5 秒依序發布一個溫度數據
#       15, 22, 18, 33, 27, 39, 12, 25, 31, 14（發完後循環）
#       Payload 為純數字字串，Dashboard 折線圖可直接使用
#
# 訂閱：訂閱命令主題，依指令控制板載 LED
#       b"ON"    -> LED 亮起
#       b"OFF"   -> LED 熄滅
#       b"BLINK" -> LED 閃爍 5 次，每次間隔約 0.2 秒
#
# 結構：mqtt_callback(topic, msg) 顯示收到的訊息內容
#       client.set_callback(mqtt_callback)
#       主迴圈使用 client.check_msg()（非阻塞）
# ======================================================

import network
from machine import Pin
import time
from simple import MQTTClient

# 網路設定（請自行填入，勿公開）
ssid = "YOUR_WIFI_SSID"
password = "YOUR_WIFI_PASSWORD"

# ============
# Wi-Fi 連線
# ============

def wifi_connect(ssid, password):
    wlan = network.WLAN(network.STA_IF)
    wlan.active(True)
    wlan.connect(ssid, password)

    print("Wi-Fi 連線中...")
    while not wlan.isconnected():
        time.sleep(0.2)

    print("連線成功！IP：", wlan.ifconfig()[0])
    return wlan

# ============
# MQTT 回呼函式
# ============

LED = Pin("LED", Pin.OUT)
LED.off()

def mqtt_callback(topic, msg):
    # 顯示收到的訊息內容
    print("\n====== 收到 MQTT 訊息 ======")
    print("主題：", topic.decode())
    print("內容：", msg)

    if msg == b"ON":
        LED.on()
        print("動作：LED 亮起")

    elif msg == b"OFF":
        LED.off()
        print("動作：LED 熄滅")

    elif msg == b"BLINK":
        print("動作：LED 閃爍 5 次")
        # 一次閃爍 = 亮 0.2 秒 + 滅 0.2 秒，共 5 次
        for i in range(5):
            LED.on()
            time.sleep(0.2)
            LED.off()
            time.sleep(0.2)
        print("閃爍完成")

    else:
        print("動作：未知指令，忽略")

# ============
# MQTT 初始化
# ============

MQTT_BROKER = "mqttgo.io"
CLIENT_ID = "MQTTGO-YOUR_ID-pico2w"            # 每台 Pico 改不同 ID
PUB_TOPIC = b"TTUhome/YOUR_ID/temp"            # 發布溫度的 topic
SUB_TOPIC = b"TTUhome/YOUR_ID/cmd"             # 訂閱命令的 topic

def mqtt_connect():
    client = MQTTClient(CLIENT_ID, MQTT_BROKER)
    client.set_callback(mqtt_callback)
    client.connect()

    print("MQTT 連線成功！")
    client.subscribe(SUB_TOPIC)
    print("訂閱主題：", SUB_TOPIC)

    return client

# ============
# 溫度資料
# ============

TEMP_DATA = [15, 22, 18, 33, 27, 39, 12, 25, 31, 14]
data_index = 0

# ============
# 主程式開始
# ============

# 1. 連上 Wi-Fi
wifi = wifi_connect(ssid, password)

# 2. 連上 MQTT Broker
client = mqtt_connect()

# 3. 主迴圈：每 5 秒 Publish，並非阻塞式接收
last_pub = time.ticks_ms()

try:
    while True:
        # 處理訂閱訊息（非阻塞，沒有訊息會立即返回）
        client.check_msg()

        # 每 5 秒發布一筆溫度
        now = time.ticks_ms()
        if time.ticks_diff(now, last_pub) >= 5000:
            msg = str(TEMP_DATA[data_index])
            client.publish(PUB_TOPIC, msg)
            print("已傳送：", msg,
                  "({}/{})".format(data_index + 1, len(TEMP_DATA)))

            # 下一筆，發完循環
            data_index = (data_index + 1) % len(TEMP_DATA)
            last_pub = now

        time.sleep(0.1)

finally:
    LED.off()
    try:
        client.disconnect()
    except Exception:
        pass
    print("程式結束")
