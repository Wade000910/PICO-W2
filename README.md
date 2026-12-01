# PICO-W2 — Raspberry Pi Pico 2 W (MicroPython) 硬體與既有程式紀錄

本儲存庫收錄目前 **Raspberry Pi Pico 2 W (RP2350)** 裝置上既有的 MicroPython 程式碼、周邊驅動模組與硬體腳位配置，作為後續擴充新功能前的基準版本（板內既有程式保持原樣不修改）。

> **執行環境**：MicroPython v1.29.0 (`Raspberry Pi Pico 2 W with RP2350`)

---

## 硬體設備與接線總覽

### 目前實測連線中的硬體
| 裝置 | 型號／規格 | 介面 / 腳位 | 備註 |
| --- | --- | --- | --- |
| 主控晶片 | **Raspberry Pi Pico 2 W** (RP2350) | USB CDC / Wi-Fi | MicroPython v1.29.0 |
| OLED 顯示器 | **NFP1315-61AYC96U.3U EK7** (0.96" 128×64, SSD1315) | I2C0 (`GP0` SDA / `GP1` SCL), 位址 `0x3C` | 相容 `ssd1306` 驅動 |
| 六軸感測器 | **MPU6050** (3 軸加速度 + 3 軸陀螺儀) | I2C0 (`GP4` SDA / `GP5` SCL), 位址 `0x68` | 由 `main.py` 使用 |
| 旋鈕 | **B10K** 10kΩ 線性可變電阻 | `GP26` (`ADC0`) | `read_u16()` 範圍 `0~65535` |
| 超音波測距 | **HC-SR04** | `TRIG = GP16` / `ECHO = GP17` | `ECHO` 需經分壓轉 3.3V |

### [`board_config.py`](board_config.py) 內其他共用腳位定義
- `START_PIN = 14`（`GP14`，按鈕接 GND + `PULL_UP`）
- `STOP_PIN = 13`（`GP13`，按鈕接 GND + `PULL_UP`）
- `RUN_PIN = 15`（`GP15`，外接 LED）
- `ALIVE_PIN = "LED"`（Pico 2 W 板載 LED）
- `DHT_PIN = 4`（`GP4`，DHT11 溫濕度感測器；目前未接上裝置，且 `GP4` 目前由 `main.py` 的 MPU6050 SDA 使用）

---

## 檔案清單

### 開機主程式與周邊模組
| 檔案 | 說明 |
| --- | --- |
| `main.py` | 目前開機執行程式：MPU6050 簡報手勢控制器（校正基準後輸出 `CMD_NEXT` / `CMD_PREV` / `CMD_BLACK` / `CMD_ESC` / `CMD_START`） |
| `board_config.py` | I4820 周邊與 LAB 共用腳位與參數設定 |
| `display_io.py` | OLED (`SoftI2C`, GP0/GP1, `0x3C`) 初始化輔助函式 `make_display()` |
| `ultrasonic.py` | `Ultrasonic` 類別（HC-SR04 測距與錯誤狀態回報） |
| `sensorTest.py` | HC-SR04 連續測距測試腳本 |
| `dht_io.py` | `DHTSensor` 類別（DHT11 至少 2000ms 間隔防呆讀取） |

### 單元測試與 LAB 整合程式
| 檔案 | 說明 |
| --- | --- |
| `a1_adc_shell.py` | 旋鈕 ADC 原始值與百分比測試 |
| `a2_i2c_scan.py` | GP0/GP1 I2C 掃描與 OLED 位址檢查 |
| `a3_oled_text.py` | OLED 文字輸出測試 |
| `lab_a_knob_oled.py` | 旋鈕即時數值顯示於 OLED |
| `lab01.py` | 按鈕（START/STOP）與 RUN LED 狀態機 |
| `lab02.py` | 旋鈕位置 + 按鈕縮放 OLED 方塊 |
| `lab03.py` | AMR 控制模擬：旋鈕設定速度、按鈕切換 RUN/STOP、LED 閃爍、OLED 顯示 |
| `lab04.py` | AMR 系統：HC-SR04 超音波避障／靠站、旋鈕、按鈕中斷、OLED 顯示 |
| `lab05.py` | 環境監測站：DHT11 + 旋鈕門檻 + 按鈕警報確認 + LED 警示 + OLED 雙頁顯示 |
| `lab07.py` | Wi-Fi + MQTT 訂閱 `roi_count` 並更新至 OLED |
| `ventilation_station_15s_LED.py` | 環境監測與換氣紀錄系統（DHT11 + 中位數／移動平均 + 旋鈕門檻 + ThingSpeak 上傳） |

### 網路與連線範例
| 檔案 | 說明 |
| --- | --- |
| `01_wifi_scan.py` | 掃描周圍 Wi-Fi 熱點 |
| `02_wifi_connect.py` | Wi-Fi 連線範例 |
| `03_ntp_time.py` | Wi-Fi + NTP 台灣時間 (UTC+8) 校時範例 |
| `04_json_demo.py` | JSON 解析範例 |
| `05_http_aqi.py` | HTTP 抓取環境部 AQI API + 室內外環境判斷範例 |
| `wifi 01hw.py` | Wi-Fi 訊號強度與 NTP 時間顯示於 OLED |
| `9_mqttclint.py` | MQTT 發布溫度與訂閱控制板載 LED (`ON` / `OFF` / `BLINK`) |
| `9_mqtt_offline.py` | MQTT 環境監測 + 換氣控制 + 斷線本地暫存 (`offline.csv`) 補傳 |

### 板內第三方函式庫
- `ssd1306.py`、`lib/ssd1306.py`（含 `dist-info`）
- `simple.py`、`lib/umqtt/simple.py`（`umqtt.simple` MQTT 客戶端，含 `dist-info`）
- `requests.py`、`ntptime.py`

---

## 機密與敏感欄位說明（公開版本）
為避免憑證與個人資訊外洩，公開儲存庫已將原本寫在範例中的敏感字串替換為佔位符（Pico 裝置端原檔維持不變）：
- Wi-Fi SSID / 密碼 → `YOUR_WIFI_SSID`、`YOUR_WIFI_PASSWORD`
- ThingSpeak Write API Key → `YOUR_THINGSPEAK_WRITE_API_KEY`
- 環境部 AQI API Key → `YOUR_MOENV_API_KEY`
- 學號／Topic 識別字串 → `YOUR_STUDENT_ID`、`YOUR_ID`

使用網路相關程式前，請自行填回對應的測試設定。
