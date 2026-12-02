# 期中專題（進階版）：物料搬運狀態監測與事件分級回報

本資料夾為 **Raspberry Pi Pico 2 W** 進階版期中專題實作，**完全獨立於根目錄原本的基礎程式（原檔未修改）**。

放在箱子上的小盒子：用 MPU6050 慣性感測器與 HC-SR04 超音波感測器判斷箱子「被怎麼搬」，異常時分級警報，並用 MQTT 回報到儀表板。

## 檔案說明
| 檔案 | 用途 |
| --- | --- |
| [`midterm_box_monitor.py`](midterm_box_monitor.py) | 單一主程式（感測、互補濾波、5 階段狀態機、4 級事件分級、規則式 11 特徵分類、MQTT） |
| [`secrets.example.py`](secrets.example.py) | Wi-Fi 與 MQTT 設定範本（實機使用時複製為 `secrets.py` 上傳至 Pico，`secrets.py` 不進 GitHub） |
| [`test_midterm_box_monitor.py`](test_midterm_box_monitor.py) | 電腦端模擬與單元測試（30 項，用假資料驗證邏輯） |
| [`test_records/`](test_records/測試紀錄.md) | 實機測試紀錄（逐項條件、預期、實際、成功次數）與原始輸出 |

---

## 功能
| 功能 | 說明 |
| --- | --- |
| 搬運流程判斷 | 靜止 → 抬起 → 搬運 → 放下 → 靜止，另有滑動、保持離地 |
| 異常偵測與分級 | 傾斜警告／警報、自由落體與落地撞擊、翻覆（超過 120°）、感測器故障；分一般、警告、警報、嚴重四級 |
| 解除警報 | 警報要在靜止並擺正後才能解除；可用按鈕或 MQTT 指令 `ACK` |
| 規則式動作分類 | 每 1 秒取 11 個特徵，用門檻規則分成 still／carry／shake／tilt／impact／drop（**不是機器學習模型**） |
| 資料錄製 | 指令 `REC <label>` 把特徵寫入 `dataset.csv`，供之後訓練使用 |
| MQTT 回報 | 加密連線（TLS）、遺囑訊息（斷線時 `online=0`）、事件序號 |
| 斷線暫存補傳 | 斷線期間事件存入 `box_events.jsonl`，連線後補傳 |
| 本機顯示 | 序列埠輸出（先連線狀態、再逐項數據）、OLED、LED |

## 按鈕
- **START（GPIO14）短按**：有警報時 = 解除警報；沒有警報時 = 依旋鈕設定傾斜門檻。
- **START（GPIO14）長按**：重新校準（請讓板子靜止水平放置）。
- **STOP（GPIO13）**：解除警報（程式支援；本組硬體上這一顆按鈕未測通，改用 START 短按）。

## MQTT 主題
前綴由 `secrets.py` 的 `MQTT_PREFIX` 決定，例如 `/user/YOUR_ACCOUNT/box`。

| 主題 | 內容 |
| --- | --- |
| `…/state` | 完整狀態（JSON） |
| `…/tilt`、`…/motion`、`…/dist` | 傾斜角（度）、動作強度（度/秒）、距離（公分，讀不到為 -1） |
| `…/alarm`、`…/task` | 警報等級（0／2／3）、完成的搬運次數 |
| `…/class`、`…/class_zh` | 動作分類（英文 JSON／中文文字） |
| `…/event`、`…/event_zh` | 事件（JSON／中文一行文字） |
| `…/online` | 在線 1、離線 0（遺囑訊息） |
| `…/cmd`（訂閱） | 指令：`ACK`、`CAL`、`STATS`、`GET`、`RESET`、`DEFAULT`、`PROFILE hand/agv`、`SONAR ON/OFF`、`SET`、`REC` |

---

## 組員分工與程式段落對照
[`midterm_box_monitor.py`](midterm_box_monitor.py) 內部已依四個工作區塊分段標註，方便每位組員講解自己負責的判斷依據：
1. **Part 1 感測與濾波**：`IMUSensor`（MPU6050 400kHz ±4g/±500dps DLPF=44Hz 50Hz取樣）、`SonarSensor`（HC-SR04 3點中位數、`SONAR_TIMEOUT_US=5000`）、`ComplementaryTiltEstimator`（向量式互補濾波 4% 加速度修正 + 純加速度角度對照）。
2. **Part 2 事件與流程**：`BoxMonitorEngine`（優先序 `FAULT > CRITICAL > ALARM > TILT_WARN > 流程階段`、5 階段 `REST → LIFT → CARRY → PLACE → REST` + `SLIDE`/`HOLD`、自由落體 `h = ½gt²` 與落地撞擊峰值、120° 翻覆、`lat_ms` / `held_ms`、ACK 鎖定解除）。
3. **Part 3 MQTT 與斷線處理**：`BoxMonitorApp`（`set_last_will` 遺囑 `online=0`、事件序號 `seq`、`box_events.jsonl` 斷線暫存補傳、`PROFILE hand/agv`、`SONAR ON/OFF`、`SET` 範圍檢查與持久化）。
4. **Part 4 AI 特徵與錄製**：`extract_features()`（1 秒 11 特徵）、`classify()`（規則分類 `still/carry/shake/tilt/impact/drop` 發布至 `…/class`）、`REC <label>` / `REC STOP` 寫入 `dataset.csv`。

---

## 驗證狀態
### 電腦端模擬（30 項測試，全部通過）
```bash
python3 midterm_project/test_midterm_box_monitor.py
```
用假資料驗證邏輯，**不等於實機準確度**。

### Pico 2 W 實機（已實測）
| 項目 | 結果 |
| --- | --- |
| MPU6050 讀取、靜止校準 | 識別碼 0x68，靜止時加速度約 1.04 g、傾斜約 0 至 2° |
| 取樣率 | 約 48 至 51 Hz；連線瞬間與搬動時偶有漏取樣（80 秒累計漏 38 次） |
| 搬運流程 | 拿起、搬運、放下、任務完成可走完一輪 |
| 傾斜警報 | 傾斜約 44° 持續 2 秒升為警報 |
| 翻覆 | 約 126° 至 136° 判為嚴重警報（延遲約 0.5 秒） |
| 落地撞擊 | 輕放約 3 cm 高度，記錄撞擊峰值約 4 g |
| 解除警報 | START 短按可解除傾斜警報 |
| Wi-Fi 與 MQTT（TLS） | 連線成功，伺服器端可見流量；斷線期間 38 筆事件連線後一次補傳 |
| OLED | 可顯示狀態（照片可見 CRITICAL／FLIP／NET:ON） |

### 實機逐項測試結果（2026-12-02，詳見 [測試紀錄](test_records/測試紀錄.md)）
以事件次數計，不以秒數計；「判定」是板子實際記錄到的事件數，操作者次數未必精確，差異都在紀錄中註明。

| 項目 | 結果 |
| --- | --- |
| 搬運流程（一般速度） | 判定 4／5，無重複計數 |
| 搬運流程（非常平穩緩慢） | 0／5，無法辨識（已知限制） |
| 傾斜警報＋按鈕解除 | 5／5，解除 5／5，警告到警報約 2.0 秒 |
| 翻覆＋按鈕解除 | 判定 4／5，解除 4／4（1 次因未放平被正確拒絕） |
| 撞擊（輕放落地） | 判定 4／5（1 次放得太輕未達門檻），解除 4／4 |
| 誤判：拿起後放回 | 5 次被合併成 1 次搬運，多計 1 次任務（已知誤判） |
| 誤判：短暫傾斜 | 判定 3／5，誤報 0 |
| 連續操作（第一輪） | 判定 4／5，無重複計數；時間約 82 秒，**未達 3 分鐘，待補測** |
| 感測失敗與恢復（拔 SDA 線） | 偵測 3／3、自動恢復 3／3 |
| 設定變更（`SET tilt_th`） | 門檻 30→55 後同樣傾斜不再警報，改回 30 成功 |
| MQTT 指令 | 13 個指令中 11 個有明確回應；`GET`、`STATUS` 被接受但回應在非公開主題，未確認內容 |
| 網路中斷與恢復（關熱點） | **待測** |

### 尚未驗證／已知限制
- **超音波距離**：有讀數，但大部分時間讀不到（-1），未與實際距離對照，可靠度未確認。
- **規則門檻**（傾斜、搖晃、撞擊等）未針對本組箱子調校；靜止時加速度約 1.04 g（比 1.00 高約 4%），可能影響以加速度大小判斷的門檻。
- 搬動剛開始時狀態會在「抬起」與「靜止」間抖動，產生多筆很短的搖晃事件。
- 連線瞬間 Wi-Fi 晶片偶爾卡住，需重新啟動 Wi-Fi 才連得上（原因未查）。
- 連續動作之間若沒有靜止約 3 秒，事件可能被合併或漏掉（拿起後放回、短暫傾斜兩項都出現）。
- 「保持離地」事件在一次搬運中重複出現（事件紀錄偏吵，不影響搬運次數）。
- 切換 `PROFILE` 會把門檻重設為該模式預設值，需再用 `SET` 調回。
- `dataset.csv` 錄製只確認有開始、停止與視窗數，檔案內容未檢查。
- 真實關閉熱點的「網路中斷與恢復」測試與 3 分鐘以上的連續操作待補測。

---

## 實機部署至 Pico 2 W
1. 將 [`secrets.example.py`](secrets.example.py) 複製為 `secrets.py` 並填入 Wi-Fi 帳密、MQTT 伺服器、帳號密碼與主題前綴。伺服器只開 TLS 時設 `MQTT_SSL = True`、`MQTT_PORT = 8883`。
2. 保留板子上既有的 `board_config.py`、`simple.py`、`ssd1306.py`（本專案不修改它們）。
3. 將 `midterm_box_monitor.py` 與 `secrets.py` 上傳至 Pico 2 W 根目錄執行。
4. 新版 MicroPython 已將 `ussl` 併入 `ssl`；程式啟用 TLS 時會自動補上別名，讓既有的 `simple.py` 可用。

## 儀表板
MQTT 服務：[mqttgo.vip](https://mqttgo.vip)（免費方案：10 個同時連線、每月 10 GB 流量，私有主題空間為 `/user/{帳號}/#`；加密連線 TLS 8883，無 TCP 1883）。

**公開儀表板（唯讀）：** <https://mqttgo.vip/dashboard/wade0910/a1zstNd5dw3q4LMNfVL8>（只公開顯示用主題；控制主題 `…/cmd` 未公開，所以這個頁面不能遠端解除警報。板子沒開機時資料不會更新。）

在該服務的儀表板建立面板，各自訂閱上表主題：連線狀態（`online`，數值）、動作分類（`class_zh`，文字）、警報等級（`alarm`，半圓 0 至 3）、傾斜角（`tilt`，折線 0 至 180°）、動作強度（`motion`，折線）、超音波距離（`dist`，數值）、搬運次數（`task`，數值）、事件紀錄（`event_zh`，記錄）、解除警報（按鈕，對 `cmd` 送 `ACK`）。
