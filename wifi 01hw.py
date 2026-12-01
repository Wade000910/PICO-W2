from time import sleep_ms, localtime, time
import network
import ntptime
import board_config as C
from display_io import make_display

# -------------------------
# 1. 硬體初始化 (沿用你原本成功的模組)
# -------------------------
oled = make_display()

# ================= Wi-Fi 熱點設定 =================
SSID = "YOUR_WIFI_SSID"      # 請確認你的 iPhone 熱點名稱
PASSWORD = "YOUR_WIFI_PASSWORD"  # 請確認密碼

# -------------------------
# 2. 啟動 Wi-Fi 連線
# -------------------------
wlan = network.WLAN(network.STA_IF)
wlan.active(True)
wlan.connect(SSID, PASSWORD)

# 顯示連線狀態
oled.fill(0)
oled.text("Connecting...", 0, 0)
oled.text(f"SSID: {SSID[:10]}", 0, 16)
oled.show()

# 等待連線
for _ in range(20):
    if wlan.isconnected():
        break
    sleep_ms(500)

# -------------------------
# 3. 驗證連線與 NTP 校時
# -------------------------
if wlan.isconnected():
    print("Wi-Fi 連線成功！IP:", wlan.ifconfig()[0])
    try:
        ntptime.settime()  
        print("NTP 校時完成！")
    except Exception as e:
        print("NTP 校時失敗:", e)
else:
    print("Wi-Fi 連線失敗，請確認 iPhone 個人熱點與相容性已開啟。")

# -------------------------
# 4. 主迴圈：即時顯示時間與 Wi-Fi 狀態
# -------------------------
while True:
    if wlan.isconnected():
        # 取得訊號強度
        rssi = wlan.status('rssi')
        
        # 取得台灣時區 (UTC+8) 的時間 tuple
        t = localtime(time() + 8 * 3600)
        
        # 依據格式 %04d/%02d/%02d 與 %02d:%02d:%02d 處理字串
        date_str = "%04d/%02d/%02d" % t[:3]
        time_str = "%02d:%02d:%02d" % t[3:6]
        
        # 刷新 OLED 畫面
        oled.fill(0)
        oled.text(f"SSID: {SSID[:10]}", 0, 0)
        oled.text(f"RSSI: {rssi} dBm", 0, 16)
        oled.text(f"Date: {date_str}", 0, 32)
        oled.text(f"Time: {time_str}", 0, 48)
        oled.show()
        
        # 同步輸出至終端機
        print(f"SSID: {SSID} | RSSI: {rssi}dBm | Date: {date_str} | Time: {time_str}")
    else:
        oled.fill(0)
        oled.text("Wi-Fi Disconnected", 0, 0)
        oled.show()

    sleep_ms(1000)