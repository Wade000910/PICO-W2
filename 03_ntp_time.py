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

import ntptime

ntptime.host = "pool.ntp.org"
ntptime.settime()  # 系統時鐘保持 UTC

while True:
    t = time.localtime(time.time() + 8 * 3600)  # 台灣 UTC+8
    print("%04d/%02d/%02d %02d:%02d:%02d" % t[:6])
    time.sleep(1)
