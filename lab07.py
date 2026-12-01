import json
import time
from machine import Pin, SoftI2C
import network
from ssd1306 import SSD1306_I2C
from umqtt.simple import MQTTClient

# ================= 1. Wi-Fi 設定 =================
WIFI_SSID = "YOUR_WIFI_SSID"
WIFI_PASSWORD = "YOUR_WIFI_PASSWORD"

# ================= 2. MQTT 設定 =================
MQTT_BROKER = "broker.hivemq.com"
MQTT_PORT = 1883
MQTT_CLIENT_ID = "pico2w_YOUR_STUDENT_ID"
MQTT_TOPIC = b"ttu/lab/yolo26/roi_count/YOUR_STUDENT_ID"  #

# ================= 3. OLED 設定 (SoftI2C 100kHz, GP0=SDA, GP1=SCL, 0x3C) =================
i2c_oled = SoftI2C(sda=Pin(0), scl=Pin(1), freq=100_000)
oled = SSD1306_I2C(128, 64, i2c_oled, addr=0x3C)


def show_oled(l1="", l2="", l3="", l4=""):
  oled.fill(0)
  if l1:
    oled.text(str(l1)[:16], 0, 0)
  if l2:
    oled.text(str(l2)[:16], 0, 16)
  if l3:
    oled.text(str(l3)[:16], 0, 32)
  if l4:
    oled.text(str(l4)[:16], 0, 48)
  oled.show()


def connect_wifi():
  show_oled("ID: YOUR_STUDENT_ID", "Connecting WiFi...")
  wlan = network.WLAN(network.STA_IF)
  wlan.active(True)
  if not wlan.isconnected():
    wlan.connect(WIFI_SSID, WIFI_PASSWORD)
    while not wlan.isconnected():
      time.sleep(0.5)
  ip = wlan.ifconfig()[0]
  print("WiFi connected! IP:", ip)
  show_oled("ID: YOUR_STUDENT_ID", "WiFi OK", ip)
  time.sleep(1)


def on_mqtt_message(topic, msg):
  raw = msg.decode("utf-8", "ignore")
  print("收到 MQTT 訊息:", raw)
  try:
    data = json.loads(raw)
    cnt = data.get("count", "-")
    conf = data.get("conf", "-")
  except Exception:
    cnt = raw
    conf = "-"

  show_oled(
      "ID: YOUR_STUDENT_ID",
      f"ROI Count: {cnt}",
      f"Conf: {conf}",
      "MQTT Updated",
  )


def connect_mqtt():
  show_oled("ID: YOUR_STUDENT_ID", "Conn MQTT...")
  client = MQTTClient(
      client_id=MQTT_CLIENT_ID,
      server=MQTT_BROKER,
      port=MQTT_PORT,
      keepalive=60,
  )
  client.set_callback(on_mqtt_message)
  client.connect()
  client.subscribe(MQTT_TOPIC)
  print("已訂閱 Topic:", MQTT_TOPIC)
  show_oled("ID: YOUR_STUDENT_ID", "Ready for MQTT", "Sub: roi_count", "Waiting...")
  return client


# ================= 4. 主程式 =================
connect_wifi()
mqtt_client = connect_mqtt()

while True:
  try:
    mqtt_client.check_msg()
    time.sleep(0.1)
  except Exception as e:
    print("MQTT 連線中斷，準備重連:", e)
    time.sleep(2)
    try:
      connect_wifi()
      mqtt_client = connect_mqtt()
    except Exception as e2:
      print("重連失敗:", e2)
      time.sleep(2)