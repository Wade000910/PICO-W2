"""I4820 共用接腳設定 v1：周邊 LAB 與後續系統整合均沿用。"""
START_PIN = 14
STOP_PIN = 13
RUN_PIN = 15                 # 周邊測試維持關閉；後續可改 PWM
ALIVE_PIN = "LED"
I2C_ID = 0
OLED_SDA = 0
OLED_SCL = 1
I2C_FREQ = 100_000
OLED_WIDTH = 128
OLED_HEIGHT = 64
OLED_ADDR = 0x3C             # 先掃描；若模組為 0x3D，僅修改此處
POT_PIN = 26                 # ADC0，可變電阻滑動端
TRIG_PIN = 16
ECHO_PIN = 17                # HC-SR04 的 Echo 必須先經分壓
ECHO_TIMEOUT_US = 30_000     # 等待與量測階段各有此逾時值
SAMPLE_GAP_MS = 200          # 量測結束後等待，不是精確固定週期
# DHT11 溫濕度感測器
DHT_PIN = 4
DHT_SAMPLE_MS = 2000
