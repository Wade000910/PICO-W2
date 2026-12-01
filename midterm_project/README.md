# 期中專題（進階版）：物料搬運狀態監測與事件分級回報

本資料夾為 **Raspberry Pi Pico 2 W** 進階版期中專題實作，**完全獨立於根目錄原本的基礎程式（原檔未修改）**。

## 檔案說明
| 檔案 | 用途 |
| --- | --- |
| [`midterm_box_monitor.py`](midterm_box_monitor.py) | 單一主程式（內建感測、互補濾波、5 階段狀態機、4 級事件分級、AI 11 特徵與 MQTT） |
| [`secrets.example.py`](secrets.example.py) | Wi-Fi 與 MQTT 設定範本（實機使用時複製為 `secrets.py` 上傳至 Pico） |
| [`test_midterm_box_monitor.py`](test_midterm_box_monitor.py) | 電腦端模擬與單元測試套件（14 項測試，涵蓋 3 分鐘連續操作與異常模擬） |

---

## 組員分工與程式段落對照
[`midterm_box_monitor.py`](midterm_box_monitor.py) 內部已依四個工作區塊分段標註，方便每位組員講解自己負責的判斷依據：
1. **Part 1 感測與濾波**：`IMUSensor`（MPU6050 400kHz ±4g/±500dps DLPF=44Hz 50Hz取樣）、`SonarSensor`（HC-SR04 3點中位數、`SONAR_TIMEOUT_US=5000`）、`ComplementaryTiltEstimator`（向量式互補濾波 4% 加速度修正 + 純加速度角度對照）。
2. **Part 2 事件與流程**：`BoxMonitorEngine`（優先序 `FAULT > CRITICAL > ALARM > TILT_WARN > 流程階段`、5 階段 `REST → LIFT → CARRY → PLACE → REST` + `SLIDE`/`HOLD`、自由落體 `h = ½gt²` 與落地撞擊峰值、120° 翻覆、`lat_ms` / `held_ms`、ACK 鎖定解除）。
3. **Part 3 MQTT 與斷線處理**：`BoxMonitorApp`（`set_last_will` 遺囑 `online=0`、事件序號 `seq`、`box_events.jsonl` 斷線暫存補傳、`PROFILE hand/agv`、`SONAR ON/OFF`、`SET` 範圍檢查與持久化）。
4. **Part 4 AI 特徵與錄製**：`extract_features()`（1 秒 11 特徵）、`classify()`（規則分類 `still/carry/shake/tilt/impact/drop` 發布至 `…/class`）、`REC <label>` / `REC STOP` 寫入 `dataset.csv`。

---

## 電腦端模擬驗證
```bash
python3 midterm_project/test_midterm_box_monitor.py
```

## 實機部署至 Pico 2 W
1. 將 [`secrets.example.py`](secrets.example.py) 複製為 `secrets.py` 並填入 Wi-Fi 帳密與 MQTT 前綴。
2. 保留板子上既有的 `board_config.py`、`simple.py`、`ssd1306.py`。
3. 將 `midterm_box_monitor.py` 與 `secrets.py` 上傳至 Pico 2 W 根目錄執行測試。
