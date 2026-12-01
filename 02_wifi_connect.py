import network
import time

ssid = "YOUR_WIFI_SSID"
password = "YOUR_WIFI_PASSWORD"

wlan = network.WLAN(network.STA_IF)
wlan.active(True)
wlan.connect(ssid, password)

for i in range(20):
    if wlan.isconnected():
        break
    print("連線中...")
    time.sleep(0.5)

if not wlan.isconnected():
    wlan.disconnect()
    raise OSError("Wi-Fi 連線失敗，請檢查熱點與帳密")

print("已連線，IP：", wlan.ifconfig()[0])

print("RSSI：", wlan.status("rssi"), "dBm")
