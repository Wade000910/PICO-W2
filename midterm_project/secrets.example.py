# 複製此檔案為 secrets.py 並填入實際連線設定（secrets.py 已列入 .gitignore，不會上傳到 GitHub）

WIFI_SSID = "YOUR_WIFI_SSID"
WIFI_PASSWORD = "YOUR_WIFI_PASSWORD"

MQTT_BROKER = "mqttgo.io"
MQTT_PORT = 1883
# 伺服器需要帳號密碼時才填；沒有就留 None
# 伺服器只開 TLS（例如 8883）時設 MQTT_SSL = True 並把 MQTT_PORT 改成 8883
MQTT_SSL = False
MQTT_USER = None
MQTT_PASSWORD = None
MQTT_CLIENT_ID = "MQTTGO-YOUR_ID-box9"
MQTT_PREFIX = "TTUhome/YOUR_ID/box"

DEVICE_ID = "box9"
GROUP_ID = "group9"
