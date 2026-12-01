import network
import time
import requests
import json
import dht
from machine import Pin, ADC
import board_config as C
from display_io import make_display

# ==========================================
# 1. 硬體初始化 (沿用成功模組)
# ==========================================
oled = make_display()

# 換氣扇模擬指示燈 (LED)
fan_led = Pin(C.RUN_PIN, Pin.OUT, value=0)

# 手動控制按鈕
button = Pin(C.START_PIN, Pin.IN, Pin.PULL_UP)

# 旋鈕 (設定目標換氣溫度 20°C ~ 35°C)
pot = ADC(Pin(C.POT_PIN))

# DHT11 室內溫濕度感測器 (接在 GP4)
dht_sensor = dht.DHT11(Pin(C.DHT_PIN))

# HC-SR04 超音波感測器
trig = Pin(C.TRIG_PIN, Pin.OUT)
echo = Pin(C.ECHO_PIN, Pin.IN)

# ==========================================
# 2. 超音波測距函式 (判斷室內是否有人)
# ==========================================
def get_distance():
    trig.value(0)
    time.sleep_us(2)
    trig.value(1)
    time.sleep_us(10)
    trig.value(0)
    
    timeout = 30000
    start = time.ticks_us()
    
    while echo.value() == 0:
        if time.ticks_diff(time.ticks_us(), start) > timeout:
            return 999
    signal_off = time.ticks_us()
    
    while echo.value() == 1:
        if time.ticks_diff(time.ticks_us(), start) > timeout:
            return 999
    signal_on = time.ticks_us()
    
    time_passed = time.ticks_diff(signal_on, signal_off)
    distance_cm = (time_passed * 0.0343) / 2
    return distance_cm

# ==========================================
# 3. Wi-Fi 連線與 API 抓取 (已改為新莊測站)
# ==========================================
ssid = "YOUR_WIFI_SSID"
password = "YOUR_WIFI_PASSWORD"

wlan = network.WLAN(network.STA_IF)
wlan.active(True)
wlan.connect(ssid, password)

oled.fill(0)
oled.text("Connecting Wi-Fi", 0, 0)
oled.show()

for _ in range(20):
    if wlan.isconnected():
        break
    time.sleep(0.5)

print("Wi-Fi 狀態：", "已連線" if wlan.isconnected() else "未連線 (離線備援模式)")

def fetch_outdoor_aqi():
    """抓取新莊測站空氣品質 API；若失敗則回傳 None 啟動備援機制[cite: 10]"""
    if not wlan.isconnected():
        return None, None
    try:
        api_key = "YOUR_MOENV_API_KEY"
        # filters=SiteName,EQ,%E6%96%B0%E8%8E%8A -> 新莊站
        url = f"https://data.moenv.gov.tw/api/v2/aqx_p_432?api_key={api_key}&format=json&limit=1&filters=SiteName,EQ,%E6%96%B0%E8%8E%8A"
        res = requests.get(url, timeout=5)
        if res.status_code == 200:
            data = res.json()
            records = data if isinstance(data, list) else data.get("records", [])
            if records:
                aqi = int(records[0].get("aqi", 0))
                pm25 = records[0].get("pm2.5", "N/A")
                res.close()
                return aqi, pm25
        res.close()
    except Exception as e:
        print("API 讀取異常：", e)
    return None, None

# ==========================================
# 4. 主流程計時與狀態變數
# ==========================================
last_api_fetch = 0
last_dht_read = 0

outdoor_aqi = None
outdoor_pm25 = "N/A"
indoor_temp = 25.0
indoor_humi = 50.0

# ==========================================
# 5. 主控制迴圈
# ==========================================
while True:
    now = time.ticks_ms()
    
    # --- A. 讀取旋鈕：計算目標換氣溫度 (20°C ~ 35°C)[cite: 10] ---
    raw_pot = pot.read_u16()
    target_temp = 20 + (raw_pot * 15 // 65535)
    
    # --- B. 定時讀取 DHT11 (每 2 秒一次) ---
    if time.ticks_diff(now, last_dht_read) >= 2000 or last_dht_read == 0:
        try:
            dht_sensor.measure()
            indoor_temp = dht_sensor.temperature()
            indoor_humi = dht_sensor.humidity()
        except Exception:
            pass
        last_dht_read = now

    # --- C. 定時向網路更新新莊站 AQI (每 30 秒一次)[cite: 10] ---
    if time.ticks_diff(now, last_api_fetch) >= 30000 or last_api_fetch == 0:
        outdoor_aqi, outdoor_pm25 = fetch_outdoor_aqi()
        last_api_fetch = now

    # --- D. 超音波偵測室內是否有人 (距離 < 50cm 判定有人)[cite: 10] ---
    dist = get_distance()
    person_present = (dist < 50.0)

    # --- E. 智慧換氣控制邏輯決策[cite: 10] ---
    need_ventilation = (indoor_temp > target_temp) or (indoor_humi > 70)
    outdoor_air_ok = (outdoor_aqi is None) or (outdoor_aqi <= 100)

    if person_present and need_ventilation and outdoor_air_ok:
        fan_state = "ON"
        fan_led.value(1) # LED 亮模擬風扇開啟[cite: 10]
    else:
        fan_state = "OFF"
        fan_led.value(0) # LED 滅模擬風扇關閉[cite: 10]

    # --- F. OLED 資訊整合顯示[cite: 10] ---
    oled.fill(0)
    # Line 1: 室內溫濕度
    oled.text(f"In:{indoor_temp}C H:{indoor_humi}%", 0, 0)
    
    # Line 2: 人員狀態與目標設定值[cite: 10]
    person_str = "YES" if person_present else "NO"
    oled.text(f"User:{person_str} Set:{target_temp}C", 0, 16)
    
    # Line 3: 新莊站 AQI 資訊與防護狀態[cite: 10]
    if outdoor_aqi is not None:
        oled.text(f"XZ AQI:{outdoor_aqi} PM:{outdoor_pm25}", 0, 32)
    else:
        oled.text("XZ AQI: Offline", 0, 32)
        
    # Line 4: 風扇運轉狀態[cite: 10]
    oled.text(f"FAN STATUS: [{fan_state}]", 0, 48)
    oled.show()

    # --- G. 印出 Shell 資訊備查 ---
    print(f"室內:{indoor_temp}°C/{indoor_humi}% | 設定:{target_temp}°C | 有人:{person_str} | 新莊AQI:{outdoor_aqi} | 風扇:{fan_state}")

    time.sleep(0.5)