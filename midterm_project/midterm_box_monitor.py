# ============================================================================
# 期中專題（進階版）：物料搬運狀態監測與事件分級回報系統
# Hardware: Raspberry Pi Pico 2 W + MPU6050 + HC-SR04 + NFP1315 OLED
#           + B10K 旋鈕 + START/STOP 按鈕 + 外接/板載 LED
#
# 依賴板內既有檔案（不修改任何既有檔案）：
#   board_config.py、simple.py、ssd1306.py（以及選用 secrets.py）
#
# 程式四大模組分工導覽（對應組員分工與報告講解）：
#   [Part 1] 感測與濾波：IMUSensor、SonarSensor(3點中位數)、互補濾波傾斜角、低通動作量
#   [Part 2] 事件與流程：5階段搬運流程、4級事件分級、摔落/翻覆/撞擊、lat_ms/held_ms、ACK鎖定
#   [Part 3] MQTT 與斷線處理：Last Will、事件序號 seq、box_events.jsonl 斷線補傳、指令解析
#   [Part 4] AI 介面與錄製：1秒視窗 11 特徵計算、規則分類 classify()、REC 標記存 dataset.csv
# ============================================================================

import json
import math
import os
import struct
import sys
import time

try:
    import board_config as C
except ImportError:
    class _FallbackConfig:
        START_PIN = 14
        STOP_PIN = 13
        RUN_PIN = 15
        ALIVE_PIN = "LED"
        I2C_ID = 0
        OLED_SDA = 0
        OLED_SCL = 1
        I2C_FREQ = 100_000
        OLED_WIDTH = 128
        OLED_HEIGHT = 64
        OLED_ADDR = 0x3C
        POT_PIN = 26
        TRIG_PIN = 16
        ECHO_PIN = 17
    C = _FallbackConfig()

try:
    import secrets as SEC
except ImportError:
    SEC = None


def _cfg(name, default):
    return getattr(SEC, name, default) if SEC is not None else default


def _ensure_ussl():
    """新版 MicroPython 把 ussl 併入 ssl；老師的 simple.py 仍 import ussl，這裡補一個別名。"""
    if "ussl" in sys.modules:
        return
    try:
        import ussl  # noqa: F401
    except ImportError:
        import ssl
        sys.modules["ussl"] = ssl


_STATE_ZH = {
    "WAIT": "等待校準", "REST": "靜止", "LIFT": "抬起", "CARRY": "搬運", "PLACE": "放下",
    "SLIDE": "滑動", "HOLD": "保持", "TILT_WARN": "傾斜警告", "ALARM": "警報",
    "CRITICAL": "嚴重警報", "FAULT": "感測器故障",
}


_CLASS_ZH = {"still": "靜止", "carry": "搬運中", "shake": "搖晃", "tilt": "傾斜",
             "impact": "撞擊", "drop": "掉落"}

_EVENT_ZH = {
    "ACK": "已解除警報", "ACK_IGNORED": "解除鍵：目前沒有警報",
    "ACK_REJECTED": "解除被拒絕（需靜止並擺正）", "CAL_FAIL": "校準失敗", "CAL_OK": "校準完成",
    "CAL_REJECTED": "校準被拒絕", "CARRY_TIMEOUT": "搬運逾時", "CMD_UNKNOWN": "未知指令",
    "CONFIG": "設定已更新", "DROP_LANDING": "落地撞擊", "HOLD": "保持離地",
    "NET_OFFLINE": "網路斷線", "NET_ONLINE": "網路連線", "OFFLINE_FLUSH": "補傳斷線期間事件",
    "PICK_RETURN": "拿起後放回", "PICK_UP": "拿起", "PROFILE": "切換模式",
    "PROFILE_REJECTED": "模式切換被拒絕", "PUT_DOWN": "放下", "REC_START": "開始錄製",
    "REC_STOP": "停止錄製", "RESET_COUNT": "計數歸零", "SENSOR_FAULT": "感測器故障",
    "SENSOR_RECOVER": "感測器恢復", "SET_REJECTED": "設定被拒絕", "SHAKE": "搖晃",
    "SLIDE": "滑動", "SONAR_MODE": "超音波開關", "STATE": "狀態變化", "STATS": "統計回報",
    "TASK_ABORT": "任務中止", "TASK_DONE": "任務完成", "TILT_SHORT": "短暫傾斜",
    "TILT_WARN": "傾斜警告", "TILT": "傾斜警報", "FLIP": "翻覆", "DROP": "掉落",
    "IMPACT": "撞擊",
}

_LVL_ZH = {"WARN": "【警告】", "ALARM": "【警報】", "CRITICAL": "【嚴重】"}


def class_zh(label):
    return _CLASS_ZH.get(label, label)


def event_zh(data):
    """把事件字典轉成一行中文，給儀表板顯示。"""
    ev = data.get("ev", "")
    if ev == "STATE":
        text = "狀態：{} → {}".format(_STATE_ZH.get(data.get("frm"), data.get("frm")),
                                    _STATE_ZH.get(data.get("to"), data.get("to")))
    else:
        text = _EVENT_ZH.get(ev, ev)
    return "{} {}{}".format(data.get("time", ""), _LVL_ZH.get(data.get("lvl"), ""), text)


def wifi_stuck(connecting, tried_ms, now_ms, timeout_ms=None):
    """Wi-Fi 一直在「連線中」超過時限就算卡住（熱點斷線再開後，晶片可能永遠停在連線中）。"""
    if not connecting or tried_ms is None:
        return False
    limit = WIFI_STUCK_MS if timeout_ms is None else timeout_ms
    return ticks_diff(now_ms, tried_ms) >= limit


def format_status_block(wifi, mqtt, broker, queue, state, tilt, motion, dist, amag,
                        hz, skip, task, alarm, ts):
    """先列連線狀態，再一行一項列出偵測數據。"""
    if mqtt:
        mqtt_text = "已連線（{}）".format(broker)
    elif queue:
        mqtt_text = "離線，暫存 {} 筆待補傳".format(queue)
    else:
        mqtt_text = "離線"
    lines = [
        "──── 連線狀態 [{}] ────".format(ts),
        "Wi-Fi　：{}".format("已連線" if wifi else "未連線"),
        "MQTT 　：{}".format(mqtt_text),
        "──── 偵測數據 ────",
        "狀態　　：{}（{}）".format(_STATE_ZH.get(state, state), state),
        "傾斜角　：{:.1f} 度".format(tilt),
        "動作強度：{:.1f} 度/秒".format(motion),
        "距離　　：{}".format("無" if dist is None else "{:.1f} 公分".format(dist)),
        "加速度　：{:.2f} g".format(amag),
        "取樣率　：{:.0f} Hz（累計漏取樣 {}）".format(hz, skip),
        "搬運次數：{}".format(task),
        "警報　　：{}".format(alarm if alarm else "無"),
    ]
    return "\n".join(lines)


# ---- 時間工具（同時相容 MicroPython ticks_ms 與 CPython 模擬測試）----
if hasattr(time, "ticks_ms"):
    ticks_ms = time.ticks_ms
    ticks_diff = time.ticks_diff
    ticks_add = time.ticks_add
    sleep_ms = time.sleep_ms
    sleep_us = time.sleep_us
else:
    def ticks_ms():
        return int(time.monotonic() * 1000)

    def ticks_diff(a, b):
        return a - b

    def ticks_add(a, b):
        return a + b

    def sleep_ms(ms):
        time.sleep(ms / 1000.0)

    def sleep_us(us):
        time.sleep(us / 1_000_000.0)


# ============================================================================
# 全域預設設定與參數組（hand / agv）
# ============================================================================

READ_MS = 20               # 50 Hz 讀取週期
SONAR_MS = 100             # 10 Hz 超音波測距，避免拖慢 50 Hz IMU
SONAR_TIMEOUT_US = 5000    # 約 85 cm 上限，超時最多僅耗 5 ms
ALPHA_COMP = 0.04          # 互補濾波加速度修正比例（約 4%，時間常數約 0.5 秒）
ALPHA_MOTION = 0.30        # 動作量低通濾波係數
GAP_MS = 300               # 動作短暫低於門檻 300 ms 內仍視為同一段動作
TILT_HYS = 5.0             # 傾斜回差 5 度，避免臨界震盪
LANDING_WINDOW_MS = 400    # 自由落體結束後捕捉落地撞擊峰值的視窗
FAULT_LIMIT = 3            # I2C 連續失敗 3 次進入 SENSOR_FAULT
SENSOR_RETRY_MS = 2000     # 故障時每 2 秒嘗試 reinit
CAL_SAMPLES = 50           # 開機/指令校正取樣 50 筆（約 1 秒）
CAL_ACC_RANGE = 0.08       # 校正期間 |a| 變動上限
CAL_GYRO_MAX = 15.0        # 校正期間角速度上限 (dps)
LONG_PRESS_MS = 2000       # START 長按 2 秒觸發校正
POT_MIN, POT_MAX = 15, 60  # 旋鈕預覽傾斜門檻範圍
WIFI_RETRY_MS = 10000
WIFI_STUCK_MS = 20000      # Wi-Fi 一直處於「連線中」超過 20 秒視為卡住，重啟 Wi-Fi 晶片
MQTT_RETRY_MS = 3000
CHECK_MSG_MS = 50
OLED_MS = 500
PAGE_MS = 3000
CLASS_WINDOW_MS = 1000     # 1 秒 AI 特徵視窗

SETTINGS_FILE = "box_settings.json"
CAL_FILE = "box_cal.json"
EVENT_FILE = "box_events.jsonl"
EVENT_MAX = 200
DATASET_FILE = "dataset.csv"

PROFILES = {
    "hand": {
        "tilt_th": 35.0,
        "tilt_ms": 2000,
        "flip_th": 120.0,
        "flip_ms": 500,
        "move_acc": 0.08,
        "move_gyro": 25.0,
        "move_ms": 600,
        "still_ms": 1500,
        "carry_ms": 2000,
        "carry_timeout_ms": 60000,
        "impact_g": 2.5,
        "drop_g": 0.35,
        "drop_ms": 60,
        "sonar_lift_cm": 5.0,
        "status_ms": 1000,
    },
    "agv": {
        "tilt_th": 20.0,
        "tilt_ms": 1000,
        "flip_th": 120.0,
        "flip_ms": 500,
        "move_acc": 0.10,
        "move_gyro": 18.0,
        "move_ms": 800,
        "still_ms": 2000,
        "carry_ms": 3000,
        "carry_timeout_ms": 60000,
        "impact_g": 2.0,
        "drop_g": 0.35,
        "drop_ms": 60,
        "sonar_lift_cm": 5.0,
        "status_ms": 1000,
    },
}

LIMITS = {
    "tilt_th": (10, 80),
    "tilt_ms": (200, 10000),
    "flip_th": (90, 170),
    "flip_ms": (200, 5000),
    "move_acc": (0.01, 1.0),
    "move_gyro": (2, 300),
    "move_ms": (100, 5000),
    "still_ms": (200, 10000),
    "carry_ms": (0, 20000),
    "carry_timeout_ms": (5000, 300000),
    "impact_g": (1.5, 3.9),
    "drop_g": (0.1, 0.7),
    "drop_ms": (40, 1000),
    "sonar_lift_cm": (2.0, 50.0),
    "status_ms": (500, 10000),
}

INT_PARAMS = (
    "tilt_ms", "flip_ms", "move_ms", "still_ms", "carry_ms",
    "carry_timeout_ms", "drop_ms", "status_ms",
)

LVL_ORDER = {"INFO": 0, "WARN": 1, "ALARM": 2, "CRITICAL": 3}


# ============================================================================
# [Part 1 / 組員 1] 感測與濾波
#   - IMUSensor：MPU6050（GP4/GP5, 400 kHz, ±4g, ±500dps, DLPF 44Hz）
#   - SonarSensor：HC-SR04（GP16/GP17, 3 點中位數濾波）
#   - ComplementaryTiltEstimator：向量式互補濾波（陀螺儀積分 + 4% 加速度修正）
# ============================================================================

_ACCEL_MAP = {2: (0, 16384.0), 4: (1, 8192.0), 8: (2, 4096.0), 16: (3, 2048.0)}
_GYRO_MAP = {250: (0, 131.0), 500: (1, 65.5), 1000: (2, 32.8), 2000: (3, 16.4)}
_SAT_RAW = 32700

_PWR_MGMT_1 = 0x6B
_SMPLRT_DIV = 0x19
_CONFIG = 0x1A
_GYRO_CONFIG = 0x1B
_ACCEL_CONFIG = 0x1C
_ACCEL_XOUT_H = 0x3B
_WHO_AM_I = 0x75


def _vec_norm(v):
    m = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    if m < 1e-9:
        return (0.0, 0.0, 1.0), 0.0
    return (v[0] / m, v[1] / m, v[2] / m), m


def _clamp(val, lo, hi):
    return lo if val < lo else (hi if val > hi else val)


def _angle_deg(u, v):
    dot = _clamp(u[0] * v[0] + u[1] * v[1] + u[2] * v[2], -1.0, 1.0)
    return math.degrees(math.acos(dot))


def _rotate_rodrigues(vec, axis_u, theta):
    """將向量 vec 依單位軸 axis_u 旋轉 theta 弧度。"""
    c = math.cos(theta)
    s = math.sin(theta)
    ux, uy, uz = axis_u
    vx, vy, vz = vec
    dot = ux * vx + uy * vy + uz * vz
    cx = uy * vz - uz * vy
    cy = uz * vx - ux * vz
    cz = ux * vy - uy * vx
    one_c = 1.0 - c
    return (
        vx * c + cx * s + ux * dot * one_c,
        vy * c + cy * s + uy * dot * one_c,
        vz * c + cz * s + uz * dot * one_c,
    )


class IMUSensor:
    """MPU6050 同步讀取驅動（沿用既定規格：GP4/GP5、400 kHz、±4g、±500dps、DLPF=3）。"""

    def __init__(self, i2c=None, i2c_id=0, sda=4, scl=5, freq=400_000, addr=0x68,
                 accel_g=4, gyro_dps=500, dlpf=3, rate_div=9):
        if accel_g not in _ACCEL_MAP:
            raise ValueError("accel_g 只能是 2/4/8/16")
        if gyro_dps not in _GYRO_MAP:
            raise ValueError("gyro_dps 只能是 250/500/1000/2000")

        self.addr = addr
        self.accel_g = accel_g
        self.gyro_dps = gyro_dps
        self.dlpf = dlpf
        self.rate_div = rate_div
        self._accel_sel, self._a_lsb = _ACCEL_MAP[accel_g]
        self._gyro_sel, self._g_lsb = _GYRO_MAP[gyro_dps]

        if i2c is not None:
            self.i2c = i2c
        else:
            from machine import I2C, Pin
            self.i2c = I2C(i2c_id, sda=Pin(sda), scl=Pin(scl), freq=freq)

        self.who_am_i = None
        self.status = "INIT"
        self.reinit()

    def _write(self, reg, value):
        self.i2c.writeto_mem(self.addr, reg, bytes([value]))

    def reinit(self):
        try:
            self._write(_PWR_MGMT_1, 0x80)
            sleep_ms(100)
            self._write(_PWR_MGMT_1, 0x01)
            sleep_ms(10)
            self.who_am_i = self.i2c.readfrom_mem(self.addr, _WHO_AM_I, 1)[0]
            self._write(_SMPLRT_DIV, self.rate_div)
            self._write(_CONFIG, self.dlpf)
            self._write(_GYRO_CONFIG, self._gyro_sel << 3)
            self._write(_ACCEL_CONFIG, self._accel_sel << 3)
        except OSError:
            self.status = "INIT_ERROR"
            return False
        self.status = "OK"
        return True

    def read(self):
        try:
            data = self.i2c.readfrom_mem(self.addr, _ACCEL_XOUT_H, 14)
        except OSError:
            self.status = "READ_ERROR"
            return None

        ax, ay, az, temp_raw, gx, gy, gz = struct.unpack(">hhhhhhh", data)
        six = (ax, ay, az, gx, gy, gz)
        if six == (0, 0, 0, 0, 0, 0) or six == (-1, -1, -1, -1, -1, -1):
            self.status = "DATA_ERROR"
            return None

        sat_accel = max(abs(ax), abs(ay), abs(az)) >= _SAT_RAW
        sat_gyro = max(abs(gx), abs(gy), abs(gz)) >= _SAT_RAW
        self.status = "SATURATED" if (sat_accel or sat_gyro) else "OK"

        a_lsb = self._a_lsb
        g_lsb = self._g_lsb
        return {
            "ax": ax / a_lsb,
            "ay": ay / a_lsb,
            "az": az / a_lsb,
            "gx": gx / g_lsb,
            "gy": gy / g_lsb,
            "gz": gz / g_lsb,
            "temp_c": temp_raw / 340.0 + 36.53,
            "sat_accel": sat_accel,
            "sat_gyro": sat_gyro,
            "sample_ms": ticks_ms(),
        }


class SonarSensor:
    """HC-SR04 超音波感測器 + 3 點中位數濾波（低逾時防阻塞）。"""

    def __init__(self, trig_pin=None, echo_pin=None, timeout_us=SONAR_TIMEOUT_US, pulse_fn=None):
        self.timeout_us = timeout_us
        self.status = "WARMUP"
        self.history = []
        self._pulse_fn = pulse_fn
        if pulse_fn is None:
            from machine import Pin, time_pulse_us
            self.trig = Pin(C.TRIG_PIN if trig_pin is None else trig_pin, Pin.OUT, value=0)
            self.echo = Pin(C.ECHO_PIN if echo_pin is None else echo_pin, Pin.IN)
            self._time_pulse_us = time_pulse_us
        else:
            self.trig = None
            self.echo = None
            self._time_pulse_us = None

    def read_raw(self):
        if self._pulse_fn is not None:
            d = self._pulse_fn()
            self.status = "OK" if d is not None else "TIMEOUT"
            return d

        if self.echo.value():
            self.status = "ECHO_HIGH"
            return None

        self.trig.value(0)
        sleep_us(2)
        self.trig.value(1)
        sleep_us(10)
        self.trig.value(0)
        duration = self._time_pulse_us(self.echo, 1, self.timeout_us)
        if duration <= 0:
            self.status = "NO_ECHO" if duration == -2 else "PULSE_TIMEOUT"
            return None
        dist_cm = duration / 58.0
        if dist_cm < 2.0 or dist_cm > 400.0:
            self.status = "OUT_OF_RANGE"
            return None
        self.status = "OK"
        return dist_cm

    def read_median(self):
        raw = self.read_raw()
        if raw is None:
            return None
        self.history.append(raw)
        if len(self.history) > 3:
            self.history.pop(0)
        s = sorted(self.history)
        return s[len(s) // 2]

    def clear(self):
        self.history.clear()


class ComplementaryTiltEstimator:
    """向量式互補濾波：陀螺儀積分為主，穩定時以 4% 加速度方向修正飄移（τ≈0.5s）。"""

    def __init__(self, alpha=ALPHA_COMP):
        self.alpha = alpha
        self.g0 = (0.0, 0.0, 1.0)
        self.g_est = (0.0, 0.0, 1.0)
        self.tilt_comp = 0.0
        self.tilt_acc = 0.0

    def set_reference(self, g0):
        u, _ = _vec_norm(g0)
        self.g0 = u
        self.g_est = u
        self.tilt_comp = 0.0
        self.tilt_acc = 0.0

    def reset_to_accel(self, ax, ay, az):
        u, mag = _vec_norm((ax, ay, az))
        if mag > 0.2:
            self.g_est = u
            self.tilt_acc = _angle_deg(u, self.g0)
            self.tilt_comp = self.tilt_acc

    def update(self, ax, ay, az, gx_dps, gy_dps, gz_dps, dt_s):
        dt_s = _clamp(dt_s, 0.001, 0.1)

        # 1. 純加速度傾斜角（供對照與報告繪圖）
        a_unit, amag = _vec_norm((ax, ay, az))
        if amag > 0.2:
            self.tilt_acc = _angle_deg(a_unit, self.g0)

        # 2. 陀螺儀積分：感測器以 ω 旋轉時，感測器座標下的重力向量以 -ω 旋轉
        wx = math.radians(gx_dps)
        wy = math.radians(gy_dps)
        wz = math.radians(gz_dps)
        wmag = math.sqrt(wx * wx + wy * wy + wz * wz)
        if wmag > 1e-6:
            axis = (-wx / wmag, -wy / wmag, -wz / wmag)
            g_gyro = _rotate_rodrigues(self.g_est, axis, wmag * dt_s)
            g_gyro, _ = _vec_norm(g_gyro)
        else:
            g_gyro = self.g_est

        # 3. 僅在總加速度接近 1g 時融合 4% 加速度修正，防止自由落體或撞擊拉偏角度
        if 0.70 <= amag <= 1.30:
            al = self.alpha
            blended = (
                (1.0 - al) * g_gyro[0] + al * a_unit[0],
                (1.0 - al) * g_gyro[1] + al * a_unit[1],
                (1.0 - al) * g_gyro[2] + al * a_unit[2],
            )
            self.g_est, _ = _vec_norm(blended)
        else:
            self.g_est = g_gyro

        self.tilt_comp = _angle_deg(self.g_est, self.g0)
        return self.tilt_comp, self.tilt_acc, amag


# ============================================================================
# [Part 4 / 組員 4] AI 11 特徵擷取、規則分類 classify() 與資料集錄製
# ============================================================================

FEATURE_NAMES = (
    "acc_mean", "acc_std", "acc_max", "acc_min", "acc_dev_mean",
    "gyro_mean", "gyro_std", "gyro_max",
    "tilt_mean", "tilt_max", "tilt_delta",
)


def _mean_std(vals):
    n = len(vals)
    if n == 0:
        return 0.0, 0.0
    m = sum(vals) / n
    var = sum((v - m) * (v - m) for v in vals) / n
    return m, math.sqrt(var)


def extract_features(window):
    """從 1 秒視窗樣本（list of dicts: amag, acc_dev, gmag, tilt）計算 11 個特徵。"""
    if not window:
        return {k: 0.0 for k in FEATURE_NAMES}
    amags = [s["amag"] for s in window]
    devs = [s["acc_dev"] for s in window]
    gyros = [s["gmag"] for s in window]
    tilts = [s["tilt"] for s in window]

    acc_mean, acc_std = _mean_std(amags)
    acc_dev_mean = sum(devs) / len(devs)
    gyro_mean, gyro_std = _mean_std(gyros)
    tilt_mean, _ = _mean_std(tilts)

    return {
        "acc_mean": round(acc_mean, 4),
        "acc_std": round(acc_std, 4),
        "acc_max": round(max(amags), 4),
        "acc_min": round(min(amags), 4),
        "acc_dev_mean": round(acc_dev_mean, 4),
        "gyro_mean": round(gyro_mean, 2),
        "gyro_std": round(gyro_std, 2),
        "gyro_max": round(max(gyros), 2),
        "tilt_mean": round(tilt_mean, 2),
        "tilt_max": round(max(tilts), 2),
        "tilt_delta": round(max(tilts) - min(tilts), 2),
    }


def classify(features, params):
    """規則式 AI 接入介面：回傳 {'label': ..., 'conf': 0.0~1.0}。
    後半學期可直接將此函式替換為決策樹或小型神經網路推論，輸出格式與 .../class 不變。
    """
    acc_min = features["acc_min"]
    acc_max = features["acc_max"]
    acc_dev_mean = features["acc_dev_mean"]
    gyro_mean = features["gyro_mean"]
    gyro_max = features["gyro_max"]
    tilt_mean = features["tilt_mean"]
    tilt_max = features["tilt_max"]

    drop_g = params["drop_g"]
    impact_g = params["impact_g"]
    tilt_th = params["tilt_th"]
    move_acc = params["move_acc"]
    move_gyro = params["move_gyro"]

    if acc_min < drop_g:
        conf = _clamp(0.75 + (drop_g - acc_min), 0.75, 0.99)
        return {"label": "drop", "conf": round(conf, 2)}

    if acc_max >= impact_g:
        conf = _clamp(0.75 + (acc_max - impact_g) * 0.15, 0.75, 0.99)
        return {"label": "impact", "conf": round(conf, 2)}

    if tilt_mean >= tilt_th or tilt_max >= tilt_th + 10.0:
        conf = _clamp(0.70 + (tilt_max - tilt_th) * 0.008, 0.70, 0.98)
        return {"label": "tilt", "conf": round(conf, 2)}

    if acc_dev_mean > move_acc or gyro_mean > move_gyro:
        # 高持續角速度/加速度平均代表搬運；短暫尖峰較像晃動
        if gyro_max > move_gyro * 2.2 and gyro_mean < move_gyro * 0.9:
            return {"label": "shake", "conf": 0.74}
        return {"label": "carry", "conf": 0.85}

    if gyro_max > move_gyro * 1.1:
        return {"label": "shake", "conf": 0.72}

    return {"label": "still", "conf": 0.92}


# ============================================================================
# [Part 2 / 組員 2] 事件分級與 5 階段流程引擎
#   - 優先序：FAULT > CRITICAL > ALARM > TILT_WARN > 流程階段
#   - 流程階段：REST -> LIFT -> CARRY -> PLACE -> REST（含 SLIDE / HOLD）
#   - 事件含 seq、lvl（INFO/WARN/ALARM/CRITICAL）、lat_ms、held_ms
# ============================================================================

class BoxMonitorEngine:
    """純邏輯核心（可於 Pico 2 W 實機運行，亦可於電腦端完全模擬驗證）。"""

    def __init__(self, emitter=None, device_id="box9", group_id="group9",
                 sonar_enabled=True, profile="hand"):
        self.emitter = emitter if emitter is not None else (lambda kind, lvl, lat_ms, info: None)
        self.device_id = device_id
        self.group_id = group_id

        self.profile = profile if profile in PROFILES else "hand"
        self.S = dict(PROFILES[self.profile])
        self.sonar_enabled = sonar_enabled

        self.tilt_est = ComplementaryTiltEstimator(ALPHA_COMP)
        self.g0 = (0.0, 0.0, 1.0)
        self.gbias = (0.0, 0.0, 0.0)
        self.calibrated = False
        self.base_dist_cm = None

        # 濾波與瞬時數值
        self.reset_filters = True
        self.acc_dev_f = 0.0
        self.gyro_f = 0.0
        self.cur_tilt = 0.0
        self.cur_acc_tilt = 0.0
        self.cur_amag = 1.0
        self.cur_dist = None
        self.last_sample_ms = None

        # 狀態與優先序
        self.fault = False
        self.consec_fail = 0
        self.state = "WAIT"
        self.phase = "REST"
        self.alarm_level = None   # None / "ALARM" / "CRITICAL"
        self.alarm_cause = ""
        self.alarm_start_ms = None
        self.alarm_during_move = False

        # 流程計時
        self.motion_start = None
        self.last_active = 0
        self.carrying = False
        self.carry_start_ms = 0
        self.still_since = None
        self.timeout_warned = False
        self.sliding = False

        # 傾斜／翻覆／摔落計時
        self.tilt_start = None
        self.flip_start = None
        self.drop_start = None
        self.drop_active = False
        self.landing_until = None
        self.drop_fall_ms = 0
        self.drop_height_m = 0.0
        self.drop_peak_g = 0.0
        self.drop_sat = False

        # 統計與反應時間
        self.cnt = {
            "move": 0, "slide": 0, "hold": 0, "shake": 0,
            "tilt_short": 0, "alarm": 0, "crit": 0, "ack": 0,
            "task": 0, "pick_return": 0, "abort": 0, "fault": 0,
            "read_fail": 0, "sat": 0, "skip": 0,
        }
        self.lat_sum_ms = 0
        self.lat_count = 0
        self.lat_max_ms = 0

        # 週期峰值與 AI 1 秒視窗
        self.peak_acc = 0.0
        self.peak_gyro = 0.0
        self.peak_amag = 0.0
        self.period_samples = 0
        self.ai_window = []
        self.last_ai_ms = None
        self.last_class = {"label": "still", "conf": 1.0}

    def _emit(self, kind, lvl="INFO", lat_ms=0, **info):
        lat_ms = max(0, int(lat_ms))
        self.lat_sum_ms += lat_ms
        self.lat_count += 1
        if lat_ms > self.lat_max_ms:
            self.lat_max_ms = lat_ms
        self.emitter(kind, lvl, lat_ms, info)

    def apply_profile(self, name, source="MQTT"):
        name = name.strip().lower()
        if name not in PROFILES:
            self._emit("PROFILE_REJECTED", "WARN", 0, source=source, profile=name)
            return False
        self.profile = name
        self.S = dict(PROFILES[name])
        self._emit("PROFILE", "INFO", 0, source=source, profile=name)
        return True

    def set_param(self, key, value, source="MQTT"):
        if key not in LIMITS:
            self._emit("SET_REJECTED", "WARN", 0, source=source, key=key, reason="unknown key")
            return False
        lo, hi = LIMITS[key]
        try:
            v = float(value)
        except ValueError:
            self._emit("SET_REJECTED", "WARN", 0, source=source, key=key, reason="not a number")
            return False
        if not (lo <= v <= hi):
            self._emit("SET_REJECTED", "WARN", 0, source=source, key=key,
                       reason="out of range {}~{}".format(lo, hi))
            return False
        if key in INT_PARAMS:
            v = int(v)
        old = self.S[key]
        self.S[key] = v
        self._emit("CONFIG", "INFO", 0, source=source, key=key, old=old, new=v)
        return True

    def set_calibration(self, g0, gbias, base_dist_cm=None, source="BOOT"):
        self.g0, _ = _vec_norm(g0)
        self.gbias = tuple(gbias)
        self.tilt_est.set_reference(self.g0)
        self.base_dist_cm = base_dist_cm
        self.calibrated = True
        self.reset_filters = True
        self.last_sample_ms = None
        self.tilt_start = None
        self.flip_start = None
        self.drop_start = None
        self.drop_active = False
        self.landing_until = None
        self._emit("CAL_OK", "INFO", 0, source=source,
                   g0=[round(x, 3) for x in self.g0],
                   base_dist_cm=None if base_dist_cm is None else round(base_dist_cm, 1))
        self.update_state()

    def _sonar_status(self):
        """回傳 (sonar_valid, off_table)。"""
        if not self.sonar_enabled or self.cur_dist is None or self.base_dist_cm is None:
            return False, False
        off = self.cur_dist >= (self.base_dist_cm + self.S["sonar_lift_cm"])
        return True, off

    def update_state(self):
        if self.fault:
            new = "FAULT"
        elif not self.calibrated:
            new = "WAIT"
        elif self.alarm_level == "CRITICAL":
            new = "CRITICAL"
        elif self.alarm_level == "ALARM":
            new = "ALARM"
        elif self.tilt_start is not None:
            new = "TILT_WARN"
        else:
            new = self.phase

        if new != self.state:
            old = self.state
            self.state = new
            self._emit("STATE", "INFO", 0, frm=old, to=new, phase=self.phase)

    def _raise_alarm(self, lvl, cause, value, lat_ms=0, start_ms=None, **extra):
        prev_lvl = self.alarm_level
        if prev_lvl is not None and LVL_ORDER[lvl] <= LVL_ORDER[prev_lvl]:
            return
        self.alarm_level = lvl
        self.alarm_cause = cause
        if self.alarm_start_ms is None:
            self.alarm_start_ms = start_ms if start_ms is not None else ticks_ms()
        if lvl == "CRITICAL":
            self.cnt["crit"] += 1
        else:
            self.cnt["alarm"] += 1
        if self.carrying:
            self.alarm_during_move = True
        self._emit(cause, lvl, lat_ms, value=value, **extra)

    def _finish_move(self, carry_ms, now):
        if self.alarm_during_move or self.alarm_level is not None:
            self.cnt["abort"] += 1
            self._emit("TASK_ABORT", "WARN", 0, reason="alarm", carry_ms=carry_ms)
        elif self.cur_tilt > self.S["tilt_th"]:
            self.cnt["abort"] += 1
            self._emit("TASK_ABORT", "WARN", 0, reason="not upright",
                       carry_ms=carry_ms, tilt=round(self.cur_tilt, 1))
        elif carry_ms < self.S["carry_ms"]:
            self.cnt["pick_return"] += 1
            self._emit("PICK_RETURN", "INFO", 0, carry_ms=carry_ms)
        else:
            self.cnt["task"] += 1
            self._emit("TASK_DONE", "INFO", 0, task=self.cnt["task"], carry_ms=carry_ms)
        self.alarm_during_move = False

    def _judge(self, now, active, d):
        sat_accel = d["sat_accel"]
        amag = self.cur_amag
        sonar_valid, off_table = self._sonar_status()

        # ---- 1. 自由落體與摔落（CRITICAL）----
        if amag < self.S["drop_g"]:
            if self.drop_start is None:
                self.drop_start = now
            elif not self.drop_active and ticks_diff(now, self.drop_start) >= self.S["drop_ms"]:
                self.drop_active = True
                lat = ticks_diff(now, self.drop_start)
                self.drop_fall_ms = lat
                t_s = lat / 1000.0
                self.drop_height_m = round(0.5 * 9.81 * t_s * t_s, 3)
                self.drop_peak_g = amag
                self.drop_sat = sat_accel
                self._raise_alarm(
                    "CRITICAL", "DROP", round(amag, 3), lat_ms=lat,
                    start_ms=self.drop_start,
                    fall_ms=self.drop_fall_ms,
                    height_m=self.drop_height_m,
                )
        else:
            if self.drop_active:
                # 自由落體剛結束，開啟 400 ms 落地撞擊峰值捕捉視窗
                self.drop_fall_ms = ticks_diff(now, self.drop_start)
                t_s = self.drop_fall_ms / 1000.0
                self.drop_height_m = round(0.5 * 9.81 * t_s * t_s, 3)
                self.drop_active = False
                self.landing_until = ticks_add(now, LANDING_WINDOW_MS)
            self.drop_start = None

        in_landing = (self.landing_until is not None and
                      ticks_diff(self.landing_until, now) >= 0)
        if in_landing:
            if amag > self.drop_peak_g:
                self.drop_peak_g = amag
            if sat_accel:
                self.drop_sat = True
        elif self.landing_until is not None:
            self.landing_until = None
            self._emit("DROP_LANDING", "CRITICAL", 0,
                       fall_ms=self.drop_fall_ms,
                       height_m=self.drop_height_m,
                       impact_peak_g=round(self.drop_peak_g, 2),
                       sat=self.drop_sat)

        # ---- 2. 翻覆（傾斜 > 120° 持續 ≥ 0.5 秒 -> CRITICAL）----
        if self.cur_tilt > self.S["flip_th"]:
            if self.flip_start is None:
                self.flip_start = now
            elif ticks_diff(now, self.flip_start) >= self.S["flip_ms"]:
                lat = ticks_diff(now, self.flip_start)
                self._raise_alarm("CRITICAL", "FLIP", round(self.cur_tilt, 1),
                                  lat_ms=lat, start_ms=self.flip_start)
        elif self.cur_tilt < self.S["flip_th"] - TILT_HYS:
            self.flip_start = None

        # ---- 3. 撞擊（非摔落落地視窗內才獨立觸發；超量程升為 CRITICAL）----
        if not in_landing and not self.drop_active:
            if sat_accel:
                self._raise_alarm("CRITICAL", "IMPACT", round(amag, 2),
                                  lat_ms=0, start_ms=now, sat=True)
            elif amag >= self.S["impact_g"]:
                self._raise_alarm("ALARM", "IMPACT", round(amag, 2),
                                  lat_ms=0, start_ms=now, sat=False)

        # ---- 4. 傾斜警告 / 異常 ----
        if self.cur_tilt > self.S["tilt_th"]:
            if self.tilt_start is None:
                self.tilt_start = now
                self._emit("TILT_WARN", "WARN", 0, tilt=round(self.cur_tilt, 1))
            elif (self.alarm_level is None and
                  ticks_diff(now, self.tilt_start) >= self.S["tilt_ms"]):
                lat = ticks_diff(now, self.tilt_start)
                self._raise_alarm("ALARM", "TILT", round(self.cur_tilt, 1),
                                  lat_ms=lat, start_ms=self.tilt_start)
        elif self.cur_tilt < self.S["tilt_th"] - TILT_HYS:
            if self.tilt_start is not None and self.alarm_level is None:
                dur = ticks_diff(now, self.tilt_start)
                self.cnt["tilt_short"] += 1
                self._emit("TILT_SHORT", "WARN", dur, dur_ms=dur,
                           tilt=round(self.cur_tilt, 1))
            self.tilt_start = None

        # ---- 5. 搬運 5 階段流程（REST -> LIFT -> CARRY -> PLACE -> REST + SLIDE/HOLD）----
        if active:
            self.last_active = now
            if self.motion_start is None:
                self.motion_start = now
                if not self.carrying and not self.sliding:
                    self.phase = "LIFT"

        in_burst = (self.motion_start is not None and
                    ticks_diff(now, self.last_active) < GAP_MS)

        if self.motion_start is not None and not in_burst:
            dur = ticks_diff(self.last_active, self.motion_start)
            if self.sliding:
                self.sliding = False
                self.phase = "REST"
            elif not self.carrying:
                if dur < self.S["move_ms"] and self.alarm_level is None and self.tilt_start is None:
                    self.cnt["shake"] += 1
                    self._emit("SHAKE", "INFO", dur, dur_ms=dur)
                self.phase = "REST"
            self.motion_start = None

        # 動作持續 ≥ move_ms（以最後一次真正有動作的時間 last_active 計算，避免靜止等待 GAP_MS 時誤判為 PICK_UP）
        if not self.carrying and active and in_burst:
            dur_m = ticks_diff(self.last_active, self.motion_start)
            if dur_m >= self.S["move_ms"]:
                if sonar_valid and not off_table:
                    if not self.sliding:
                        self.sliding = True
                        self.phase = "SLIDE"
                        self.cnt["slide"] += 1
                        self._emit("SLIDE", "INFO", dur_m, dist=round(self.cur_dist, 1))
                else:
                    self.sliding = False
                    self.carrying = True
                    self.phase = "CARRY"
                    self.carry_start_ms = self.motion_start
                    self.still_since = None
                    self.timeout_warned = False
                    self.alarm_during_move = (self.alarm_level is not None)
                    self.cnt["move"] += 1
                    self._emit("PICK_UP", "INFO", dur_m, move=self.cnt["move"])

        if self.carrying:
            if self.alarm_level is not None:
                self.alarm_during_move = True

            elapsed_carry = ticks_diff(now, self.carry_start_ms)
            if elapsed_carry >= self.S["carry_timeout_ms"] and not self.timeout_warned:
                self.timeout_warned = True
                self._emit("CARRY_TIMEOUT", "WARN",
                           elapsed_carry - self.S["carry_timeout_ms"],
                           carry_ms=elapsed_carry)

            if in_burst:
                self.still_since = None
                self.phase = "CARRY"
            else:
                if sonar_valid and off_table:
                    # 仍在空中且無動作 -> HOLD，不判為放下
                    self.still_since = None
                    if self.phase != "HOLD":
                        self.phase = "HOLD"
                        self.cnt["hold"] += 1
                        self._emit("HOLD", "INFO", 0, dist=round(self.cur_dist, 1))
                else:
                    if self.still_since is None:
                        self.still_since = now
                        self.phase = "PLACE"
                    elif ticks_diff(now, self.still_since) >= self.S["still_ms"]:
                        self.carrying = False
                        carry_ms = ticks_diff(self.still_since, self.carry_start_ms)
                        lat = ticks_diff(now, self.still_since)
                        self.phase = "REST"
                        self._emit("PUT_DOWN", "INFO", lat, carry_ms=carry_ms)
                        self._finish_move(carry_ms, now)

        self.update_state()

    def process_imu(self, d, now, dist_cm=None):
        """處理一筆 50 Hz IMU 讀值（含選用超音波距離）。"""
        if dist_cm is not None:
            self.cur_dist = dist_cm

        if self.fault:
            self.fault = False
            self.reset_filters = True
            self._emit("SENSOR_RECOVER", "INFO", 0)
            self.update_state()
        self.consec_fail = 0
        self.period_samples += 1

        ax, ay, az = d["ax"], d["ay"], d["az"]
        gx = d["gx"] - self.gbias[0]
        gy = d["gy"] - self.gbias[1]
        gz = d["gz"] - self.gbias[2]

        dt_s = READ_MS / 1000.0
        if self.last_sample_ms is not None:
            dt_s = ticks_diff(now, self.last_sample_ms) / 1000.0
        self.last_sample_ms = now

        if self.reset_filters:
            self.tilt_est.reset_to_accel(ax, ay, az)
            self.acc_dev_f = 0.0
            self.gyro_f = 0.0
            self.reset_filters = False

        cur_tilt, acc_tilt, amag = self.tilt_est.update(ax, ay, az, gx, gy, gz, dt_s)
        self.cur_tilt = cur_tilt
        self.cur_acc_tilt = acc_tilt
        self.cur_amag = amag

        gmag = math.sqrt(gx * gx + gy * gy + gz * gz)
        acc_dev = abs(amag - 1.0)
        self.acc_dev_f += ALPHA_MOTION * (acc_dev - self.acc_dev_f)
        self.gyro_f += ALPHA_MOTION * (gmag - self.gyro_f)

        self.peak_acc = max(self.peak_acc, acc_dev)
        self.peak_gyro = max(self.peak_gyro, gmag)
        self.peak_amag = max(self.peak_amag, amag)
        if d["sat_accel"] or d["sat_gyro"]:
            self.cnt["sat"] += 1

        self.ai_window.append({
            "amag": amag,
            "acc_dev": acc_dev,
            "gmag": gmag,
            "tilt": cur_tilt,
        })

        if not self.calibrated:
            return None

        active = (self.acc_dev_f > self.S["move_acc"] or
                  self.gyro_f > self.S["move_gyro"])
        self._judge(now, active, d)

        # 1 秒視窗完成時回傳 (features, class_result)
        if self.last_ai_ms is None:
            self.last_ai_ms = now
        if ticks_diff(now, self.last_ai_ms) >= CLASS_WINDOW_MS and len(self.ai_window) >= 5:
            feats = extract_features(self.ai_window)
            cls = classify(feats, self.S)
            self.last_class = cls
            self.ai_window = []
            self.last_ai_ms = now
            return feats, cls
        return None

    def process_read_failure(self, imu_status, now):
        self.cnt["read_fail"] += 1
        self.consec_fail += 1
        if self.consec_fail >= FAULT_LIMIT and not self.fault:
            self.fault = True
            self.cnt["fault"] += 1
            self._emit("SENSOR_FAULT", "ALARM", 0, status=imu_status)
            self.update_state()

    def ack(self, source="BUTTON", now=None):
        if now is None:
            now = ticks_ms()
        if self.alarm_level is None:
            self._emit("ACK_IGNORED", "INFO", 0, source=source, reason="no alarm")
            return False
        if self.cur_tilt > self.S["tilt_th"] - TILT_HYS:
            self._emit("ACK_REJECTED", "WARN", 0, source=source,
                       reason="still tilted", tilt=round(self.cur_tilt, 1))
            return False
        is_moving = (self.acc_dev_f > self.S["move_acc"] or
                     self.gyro_f > self.S["move_gyro"] or
                     self.drop_active)
        if self.alarm_level == "CRITICAL" and is_moving:
            self._emit("ACK_REJECTED", "WARN", 0, source=source,
                       reason="critical still moving")
            return False

        held_ms = ticks_diff(now, self.alarm_start_ms) if self.alarm_start_ms is not None else 0
        cause = self.alarm_cause
        prev_lvl = self.alarm_level
        self.alarm_level = None
        self.alarm_cause = ""
        self.alarm_start_ms = None
        self.tilt_start = None
        self.flip_start = None
        self.landing_until = None
        if not self.carrying:
            self.motion_start = None
            self.sliding = False
            self.phase = "REST"
        self.cnt["ack"] += 1
        self._emit("ACK", "INFO", 0, source=source, cause=cause,
                   prev_lvl=prev_lvl, held_ms=held_ms)
        self.update_state()
        return True

    def reset_counters(self, source="MQTT"):
        for k in self.cnt:
            self.cnt[k] = 0
        self.lat_sum_ms = 0
        self.lat_count = 0
        self.lat_max_ms = 0
        self._emit("RESET_COUNT", "INFO", 0, source=source)

    def stats_dict(self):
        avg_lat = round(self.lat_sum_ms / self.lat_count, 1) if self.lat_count else 0.0
        d = dict(self.cnt)
        d["lat_avg_ms"] = avg_lat
        d["lat_max_ms"] = self.lat_max_ms
        return d


# ============================================================================
# [Part 3 / 組員 3] MQTT 與斷線處理 + 裝置主迴圈（Pico 2 W 實機運作）
# ============================================================================

def _load_json(name):
    try:
        with open(name) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _save_json(name, data):
    try:
        with open(name, "w") as f:
            json.dump(data, f)
    except OSError as e:
        print("存檔失敗：", name, e)


class BoxMonitorApp:
    """整合實體周邊、OLED/LED 顯示、MQTT Last Will、離線補傳與資料錄製的完整應用。"""

    def __init__(self):
        from machine import Pin, ADC, SoftI2C
        from simple import MQTTClient
        try:
            from ssd1306 import SSD1306_I2C
        except ImportError:
            SSD1306_I2C = None
        import network

        self.MQTTClient = MQTTClient
        self.network = network

        self.ssid = _cfg("WIFI_SSID", "YOUR_WIFI_SSID")
        self.password = _cfg("WIFI_PASSWORD", "YOUR_WIFI_PASSWORD")
        self.broker = _cfg("MQTT_BROKER", "mqttgo.io")
        self.port = _cfg("MQTT_PORT", 1883)
        self.client_id = _cfg("MQTT_CLIENT_ID", "MQTTGO-YOUR_ID-box9")
        self.mqtt_ssl = _cfg("MQTT_SSL", False)
        self.mqtt_user = _cfg("MQTT_USER", None)
        self.mqtt_password = _cfg("MQTT_PASSWORD", None)
        self.prefix = _cfg("MQTT_PREFIX", "TTUhome/YOUR_ID/box")
        self.device_id = _cfg("DEVICE_ID", "box9")
        self.group_id = _cfg("GROUP_ID", "group9")

        self.T_STATE = (self.prefix + "/state").encode()
        self.T_TILT = (self.prefix + "/tilt").encode()
        self.T_MOTION = (self.prefix + "/motion").encode()
        self.T_ALARM = (self.prefix + "/alarm").encode()
        self.T_TASK = (self.prefix + "/task").encode()
        self.T_CLASS = (self.prefix + "/class").encode()
        self.T_EVENT = (self.prefix + "/event").encode()
        self.T_EVENT_ZH = (self.prefix + "/event_zh").encode()
        self.T_CLASS_ZH = (self.prefix + "/class_zh").encode()
        self.T_CONFIG = (self.prefix + "/config").encode()
        self.T_ONLINE = (self.prefix + "/online").encode()
        self.T_DIST = (self.prefix + "/dist").encode()
        self.T_CMD = (self.prefix + "/cmd").encode()

        self.alarm_led = Pin(C.RUN_PIN, Pin.OUT, value=0)
        self.net_led = Pin(C.ALIVE_PIN, Pin.OUT)
        self.net_led.off()
        self.btn_start = Pin(C.START_PIN, Pin.IN, Pin.PULL_UP)
        self.btn_stop = Pin(C.STOP_PIN, Pin.IN, Pin.PULL_UP)
        self.pot = ADC(Pin(C.POT_PIN))

        self.imu = IMUSensor(sda=4, scl=5)
        self.sonar = SonarSensor()

        self.oled = None
        if SSD1306_I2C is not None:
            try:
                bus = SoftI2C(sda=Pin(C.OLED_SDA), scl=Pin(C.OLED_SCL),
                              freq=400_000, timeout=100_000)
                self.oled = SSD1306_I2C(C.OLED_WIDTH, C.OLED_HEIGHT, bus, addr=C.OLED_ADDR)
            except OSError as e:
                print("OLED 初始化失敗：", e)

        self.wifi_try_ms = None
        self.wlan = network.WLAN(network.STA_IF)
        self.wlan.active(True)

        self.ntp_ok = False
        self.client = None
        self.online = False
        self.seq = 0
        self.event_queue = self._count_event_file()
        self.status_dirty = True
        self.oled_cost_ms = 0
        self.last_hz = 0.0

        self.rec_label = None
        self.rec_count = 0

        self.cal_request = None
        self.status_request = False
        self.stats_request = False
        self.config_request = False

        self.last_start_val = 1
        self.last_stop_val = 1
        self.start_down_ms = None
        self.last_stop_ms = 0
        self.pot_preview = 35

        self.engine = BoxMonitorEngine(
            emitter=self._on_event,
            device_id=self.device_id,
            group_id=self.group_id,
            sonar_enabled=True,
            profile="hand",
        )
        self._load_settings()

    def _ts(self):
        t = time.localtime(time.time() + (8 * 3600 if self.ntp_ok else 0))
        return "%02d:%02d:%02d" % t[3:6]

    def _load_settings(self):
        saved = _load_json(SETTINGS_FILE)
        if not saved:
            return
        prof = saved.get("profile", "hand")
        if prof in PROFILES:
            self.engine.profile = prof
            self.engine.S = dict(PROFILES[prof])
        if "sonar" in saved:
            self.engine.sonar_enabled = bool(saved["sonar"])
        params = saved.get("params", {})
        for k in PROFILES["hand"]:
            if k in params:
                self.engine.S[k] = params[k]

    def _save_settings(self):
        _save_json(SETTINGS_FILE, {
            "profile": self.engine.profile,
            "sonar": self.engine.sonar_enabled,
            "params": self.engine.S,
        })

    def _count_event_file(self):
        try:
            with open(EVENT_FILE) as f:
                return sum(1 for line in f if line.strip())
        except OSError:
            return 0

    def _close_client(self):
        try:
            if self.client is not None and self.client.sock is not None:
                self.client.sock.close()
        except Exception:
            pass

    def _go_offline(self, reason):
        was = self.online
        self.online = False
        self.net_led.off()
        self._close_client()
        if was:
            print("\n!!!!!! 網路斷線：{} !!!!!!".format(reason))
            self._on_event("NET_OFFLINE", "WARN", 0, {"reason": reason})

    def _pub(self, topic, payload, retain=False):
        if not self.online:
            return False
        try:
            self.client.publish(topic, payload, retain=retain)
            return True
        except OSError as e:
            self._go_offline("publish failed {}".format(e))
            return False

    def _store_event(self, line):
        if self.event_queue >= EVENT_MAX:
            return
        try:
            with open(EVENT_FILE, "a") as f:
                f.write(line + "\n")
            self.event_queue += 1
        except OSError as e:
            print("事件暫存失敗：", e)

    def _on_event(self, kind, lvl, lat_ms, info):
        self.seq += 1
        data = {
            "seq": self.seq,
            "dev": self.device_id,
            "group": self.group_id,
            "ev": kind,
            "lvl": lvl,
            "lat_ms": lat_ms,
            "time": self._ts(),
            "up_s": ticks_ms() // 1000,
            "state": self.engine.state,
            "phase": self.engine.phase,
        }
        data.update(info)
        line = json.dumps(data)
        print("[EVENT]", line)
        if not self._pub(self.T_EVENT, line):
            self._store_event(line)
        else:
            self._pub(self.T_EVENT_ZH, event_zh(data).encode("utf-8"))
        self.status_dirty = True

    def _flush_events(self):
        if self.event_queue == 0:
            return
        sent = 0
        try:
            with open(EVENT_FILE) as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    self.client.publish(self.T_EVENT, line)
                    sent += 1
        except OSError:
            self._go_offline("flush failed")
            return
        try:
            os.remove(EVENT_FILE)
        except OSError:
            pass
        self.event_queue = 0
        self._on_event("OFFLINE_FLUSH", "INFO", 0, {"count": sent})

    def _publish_config(self):
        payload = json.dumps({
            "dev": self.device_id,
            "group": self.group_id,
            "profile": self.engine.profile,
            "sonar": self.engine.sonar_enabled,
            "params": self.engine.S,
        })
        self._pub(self.T_CONFIG, payload)

    def _publish_status(self):
        self.status_dirty = False
        if not self.online:
            return
        e = self.engine
        alarm_code = "3" if e.alarm_level == "CRITICAL" else ("2" if e.alarm_level == "ALARM" else "0")
        state_json = json.dumps({
            "dev": self.device_id,
            "group": self.group_id,
            "state": e.state,
            "phase": e.phase,
            "profile": e.profile,
            "sonar": e.sonar_enabled,
            "time": self._ts(),
            "up_s": ticks_ms() // 1000,
            "tilt": round(e.cur_tilt, 1),
            "acc_tilt": round(e.cur_acc_tilt, 1),
            "acc_dev": round(e.acc_dev_f, 3),
            "gyro": round(e.gyro_f, 1),
            "amag": round(e.cur_amag, 2),
            "dist": None if e.cur_dist is None else round(e.cur_dist, 1),
            "alarm": int(alarm_code),
            "lvl": e.alarm_level or "NONE",
            "cause": e.alarm_cause,
            "task": e.cnt["task"],
            "move": e.cnt["move"],
            "slide": e.cnt["slide"],
            "hold": e.cnt["hold"],
            "shake": e.cnt["shake"],
            "alarms": e.cnt["alarm"],
            "crit": e.cnt["crit"],
            "hz": round(self.last_hz, 1),
            "skip": e.cnt["skip"],
            "sat": e.cnt["sat"],
            "oled_ms": self.oled_cost_ms,
            "queue": self.event_queue,
            "seq": self.seq,
        })
        if self._pub(self.T_STATE, state_json):
            self._pub(self.T_TILT, "{:.1f}".format(e.cur_tilt))
            self._pub(self.T_MOTION, "{:.1f}".format(e.gyro_f))
            self._pub(self.T_ALARM, alarm_code)
            self._pub(self.T_TASK, str(e.cnt["task"]))
            self._pub(self.T_DIST, "{:.1f}".format(e.cur_dist) if e.cur_dist is not None else "-1")

    def _publish_class(self, cls):
        payload = json.dumps({
            "dev": self.device_id,
            "group": self.group_id,
            "label": cls["label"],
            "conf": cls["conf"],
            "rec": self.rec_label,
            "time": self._ts(),
        })
        self._pub(self.T_CLASS, payload)
        self._pub(self.T_CLASS_ZH, class_zh(cls["label"]).encode("utf-8"))

    def _record_dataset(self, feats, label):
        need_header = False
        try:
            os.stat(DATASET_FILE)
        except OSError:
            need_header = True
        try:
            with open(DATASET_FILE, "a") as f:
                if need_header:
                    f.write(",".join(FEATURE_NAMES) + ",label\n")
                vals = [str(feats[k]) for k in FEATURE_NAMES]
                vals.append(label)
                f.write(",".join(vals) + "\n")
            self.rec_count += 1
        except OSError as e:
            print("寫入 dataset.csv 失敗：", e)

    def _calibrate(self, source):
        if self.oled:
            self.oled.fill(0)
            self.oled.text("CALIBRATING", 0, 16)
            self.oled.text("KEEP STILL", 0, 32)
            self.oled.show()

        sx = sy = sz = 0.0
        sgx = sgy = sgz = 0.0
        amin, amax, gmax = 9.0, 0.0, 0.0
        dists = []
        n = 0
        for i in range(CAL_SAMPLES):
            d = self.imu.read()
            if d is not None:
                ax, ay, az = d["ax"], d["ay"], d["az"]
                amag = math.sqrt(ax * ax + ay * ay + az * az)
                amin = min(amin, amag)
                amax = max(amax, amag)
                gmax = max(gmax, math.sqrt(d["gx"] ** 2 + d["gy"] ** 2 + d["gz"] ** 2))
                sx += ax
                sy += ay
                sz += az
                sgx += d["gx"]
                sgy += d["gy"]
                sgz += d["gz"]
                n += 1
            if self.engine.sonar_enabled and i % 5 == 0:
                dist = self.sonar.read_raw()
                if dist is not None:
                    dists.append(dist)
            sleep_ms(READ_MS)

        if n < CAL_SAMPLES * 0.8:
            self._on_event("CAL_FAIL", "WARN", 0, {"source": source, "reason": "read error", "samples": n})
            return False
        if amax - amin > CAL_ACC_RANGE or gmax > CAL_GYRO_MAX:
            self._on_event("CAL_FAIL", "WARN", 0, {
                "source": source, "reason": "not still",
                "acc_range": round(amax - amin, 3), "gyro_max": round(gmax, 1),
            })
            return False

        g0 = (sx / n, sy / n, sz / n)
        gbias = (sgx / n, sgy / n, sgz / n)
        base_dist = None
        if dists:
            dists.sort()
            base_dist = dists[len(dists) // 2]

        self.engine.set_calibration(g0, gbias, base_dist, source=source)
        _save_json(CAL_FILE, {"g0": self.engine.g0, "gbias": gbias, "base_dist_cm": base_dist})
        return True

    def _load_calibration(self):
        data = _load_json(CAL_FILE)
        if data and "g0" in data and "gbias" in data:
            self.engine.set_calibration(
                data["g0"], data["gbias"], data.get("base_dist_cm"), source="BOOT_CACHE"
            )
            return True
        return False

    def _handle_command(self, text):
        parts = text.strip().split(None, 1)
        if not parts:
            return
        cmd = parts[0].upper()
        arg = parts[1].strip() if len(parts) == 2 else ""

        if cmd == "ACK":
            self.engine.ack("MQTT")
        elif cmd == "CAL":
            self.cal_request = "MQTT"
        elif cmd == "STATUS":
            self.status_request = True
        elif cmd == "STATS":
            self.stats_request = True
        elif cmd == "GET":
            self.config_request = True
        elif cmd == "RESET":
            self.engine.reset_counters("MQTT")
        elif cmd == "DEFAULT":
            prof = self.engine.profile
            self.engine.S = dict(PROFILES[prof])
            self._save_settings()
            self._on_event("CONFIG", "INFO", 0, {"source": "MQTT", "key": "ALL", "new": prof})
            self.config_request = True
        elif cmd == "PROFILE" and arg:
            if self.engine.apply_profile(arg, source="MQTT"):
                self._save_settings()
                self.config_request = True
        elif cmd == "SONAR" and arg:
            mode = arg.upper()
            if mode in ("ON", "OFF"):
                self.engine.sonar_enabled = (mode == "ON")
                self.sonar.clear()
                self._save_settings()
                self._on_event("SONAR_MODE", "INFO", 0, {"enabled": self.engine.sonar_enabled})
                self.config_request = True
            else:
                self._on_event("CMD_UNKNOWN", "WARN", 0, {"text": text[:40]})
        elif cmd == "REC" and arg:
            sub = arg.strip().lower()
            if sub == "stop":
                old = self.rec_label
                cnt_r = self.rec_count
                self.rec_label = None
                self.rec_count = 0
                self._on_event("REC_STOP", "INFO", 0, {"label": old, "windows": cnt_r})
            else:
                self.rec_label = sub
                self.rec_count = 0
                self._on_event("REC_START", "INFO", 0, {"label": sub})
        elif cmd == "SET" and "=" in arg:
            k, v = arg.split("=", 1)
            if self.engine.set_param(k.strip().lower(), v.strip(), source="MQTT"):
                self._save_settings()
                self.config_request = True
        else:
            self._on_event("CMD_UNKNOWN", "WARN", 0, {"text": text[:40]})

    def _mqtt_callback(self, topic, msg):
        try:
            self._handle_command(msg.decode())
        except Exception as e:
            print("指令處理錯誤：", e)

    def _connect_wifi(self):
        now = ticks_ms()
        connecting = self.wlan.status() == self.network.STAT_CONNECTING
        if connecting:
            if not wifi_stuck(True, self.wifi_try_ms, now):
                return
            # 卡在連線中太久：重啟 Wi-Fi 晶片再重連
            try:
                self.wlan.active(False)
                sleep_ms(200)
                self.wlan.active(True)
            except Exception:
                pass
        else:
            try:
                self.wlan.disconnect()
            except Exception:
                pass
        self.wifi_try_ms = now
        self.wlan.connect(self.ssid, self.password)

    def mqtt_client_kwargs(self):
        kw = {"port": self.port, "keepalive": 60}
        if self.mqtt_ssl:
            kw["ssl"] = True
            kw["ssl_params"] = {"server_hostname": self.broker}
        if self.mqtt_user:
            kw["user"] = self.mqtt_user
            kw["password"] = self.mqtt_password or ""
        return kw

    def _connect_mqtt(self):
        if not self.ntp_ok:
            try:
                import ntptime
                ntptime.settime()
                self.ntp_ok = True
            except Exception:
                pass
        if self.mqtt_ssl:
            _ensure_ussl()
        try:
            self.client = self.MQTTClient(self.client_id, self.broker, **self.mqtt_client_kwargs())
            self.client.set_last_will(self.T_ONLINE, b"0", retain=True, qos=0)
            self.client.set_callback(self._mqtt_callback)
            self.client.connect()
            self.client.subscribe(self.T_CMD)
        except Exception as e:
            print("MQTT 連線失敗：", e)
            self._go_offline("mqtt connect failed")
            return

        self.online = True
        self.net_led.on()
        self._pub(self.T_ONLINE, b"1", retain=True)
        self._flush_events()
        self._on_event("NET_ONLINE", "INFO", 0, {})
        self._publish_config()
        self._publish_status()

    def _update_led(self, now):
        st = self.engine.state
        if st == "FAULT":
            self.alarm_led.value((now // 150) % 2)
        elif st == "CRITICAL":
            slot = now % 1000
            self.alarm_led.value(1 if (slot < 100 or 200 <= slot < 300) else 0)
        elif st == "ALARM":
            self.alarm_led.value((now // 400) % 2)
        elif st == "TILT_WARN":
            self.alarm_led.value(1)
        else:
            self.alarm_led.value(0)

    def _draw_oled(self, now):
        if self.oled is None:
            return
        t0 = ticks_ms()
        e = self.engine
        try:
            self.oled.fill(0)
            if e.state == "FAULT":
                self.oled.text("!! SENSOR FAULT", 0, 0)
                self.oled.text(self.imu.status[:16], 0, 16)
                self.oled.text("RETRYING...", 0, 32)
            elif e.state in ("ALARM", "CRITICAL"):
                self.oled.text("!! {} !!".format(e.state), 0, 0)
                self.oled.text("CAUSE:" + e.alarm_cause[:10], 0, 14)
                self.oled.text("TILT:{:.1f} d".format(e.cur_tilt), 0, 26)
                self.oled.text("STOP = ACK", 0, 40)
                self.oled.text("NET:" + ("ON" if self.online else "OFF"), 0, 54)
            elif (now // PAGE_MS) % 2 == 0:
                self.oled.text("ADV BOX [{}]".format(e.profile.upper()), 0, 0)
                self.oled.text("ST:{} PH:{}".format(e.state[:5], e.phase[:5]), 0, 12)
                self.oled.text("T:{:.1f}/{:.0f} A:{:.2f}".format(
                    e.cur_tilt, e.S["tilt_th"], e.cur_amag), 0, 24)
                self.oled.text("CLS:{}".format(e.last_class["label"]), 0, 36)
                self.oled.text("TASK:{} POT:{}".format(e.cnt["task"], self.pot_preview), 0, 50)
            else:
                self.oled.text("STATS 2/2", 0, 0)
                self.oled.text("MV:{} SL:{} HD:{}".format(
                    e.cnt["move"], e.cnt["slide"], e.cnt["hold"]), 0, 12)
                self.oled.text("AL:{} CR:{} AK:{}".format(
                    e.cnt["alarm"], e.cnt["crit"], e.cnt["ack"]), 0, 24)
                dist_s = "{:.0f}cm".format(e.cur_dist) if e.cur_dist is not None else "--"
                self.oled.text("DST:{} Q:{}".format(dist_s, self.event_queue), 0, 36)
                self.oled.text("HZ:{:.0f} SK:{}".format(self.last_hz, e.cnt["skip"]), 0, 50)
            self.oled.show()
        except OSError:
            pass
        self.oled_cost_ms = ticks_diff(ticks_ms(), t0)

    def _short_press_action(self):
        """START 鍵短按：有警報時當解除鍵，否則照旋鈕調整傾斜門檻。"""
        return "ack" if self.engine.alarm_level else "knob"

    def _check_buttons(self, now):
        self.pot_preview = POT_MIN + self.pot.read_u16() * (POT_MAX - POT_MIN) // 65535

        v_stop = self.btn_stop.value()
        if self.last_stop_val == 1 and v_stop == 0 and ticks_diff(now, self.last_stop_ms) > 200:
            self.last_stop_ms = now
            self.engine.ack("BUTTON", now=now)
        self.last_stop_val = v_stop

        v_start = self.btn_start.value()
        if self.last_start_val == 1 and v_start == 0:
            self.start_down_ms = now
        elif self.last_start_val == 0 and v_start == 1 and self.start_down_ms is not None:
            held = ticks_diff(now, self.start_down_ms)
            self.start_down_ms = None
            if held >= LONG_PRESS_MS:
                self.cal_request = "BUTTON"
            elif held > 50:
                if self._short_press_action() == "ack":
                    self.engine.ack("BUTTON", now=now)
                elif self.engine.set_param("tilt_th", self.pot_preview, source="KNOB"):
                    self._save_settings()
                    self.config_request = True
        self.last_start_val = v_start

    def run(self):
        print("=================================================")
        print("期中專題（進階版）：物料搬運狀態監測與事件分級回報")
        print("=================================================")
        self._load_calibration()
        if self.imu.status != "OK":
            self.engine.fault = True
            self.engine.cnt["fault"] += 1
            self.engine.update_state()
        elif not self.engine.calibrated:
            while not self._calibrate("BOOT"):
                sleep_ms(2000)

        now = ticks_ms()
        next_sample = now
        last_sonar = now
        last_sensor_retry = now
        last_wifi_try = now
        last_mqtt_try = ticks_add(now, -MQTT_RETRY_MS)
        last_check = now
        last_status = now
        period_start = now
        last_oled = now
        last_cal_try = now
        dist_cm = None

        self._connect_wifi()

        try:
            while True:
                now = ticks_ms()

                # 1. 10 Hz 超音波（非阻塞低逾時）
                if self.engine.sonar_enabled and ticks_diff(now, last_sonar) >= SONAR_MS:
                    last_sonar = now
                    dist_cm = self.sonar.read_median()

                # 2. 50 Hz IMU 取樣與濾波
                late = ticks_diff(now, next_sample)
                if late >= 0:
                    if late >= READ_MS:
                        self.engine.cnt["skip"] += late // READ_MS
                        next_sample = ticks_add(now, READ_MS)
                    else:
                        next_sample = ticks_add(next_sample, READ_MS)

                    d = self.imu.read()
                    if d is None:
                        self.engine.process_read_failure(self.imu.status, now)
                    else:
                        ai_out = self.engine.process_imu(d, now, dist_cm=dist_cm)
                        if ai_out is not None:
                            feats, cls = ai_out
                            self._publish_class(cls)
                            if self.rec_label is not None:
                                self._record_dataset(feats, self.rec_label)

                if self.engine.fault and ticks_diff(now, last_sensor_retry) >= SENSOR_RETRY_MS:
                    last_sensor_retry = now
                    self.imu.reinit()
                elif (not self.engine.calibrated and self.cal_request is None and
                      ticks_diff(now, last_cal_try) >= 3000):
                    last_cal_try = now
                    self.cal_request = "BOOT"

                # 3. 按鈕與旋鈕
                self._check_buttons(now)

                # 4. 待處理校正／設定指令
                if self.cal_request is not None:
                    src = self.cal_request
                    self.cal_request = None
                    if self.engine.fault or self.engine.carrying or self.engine.alarm_level:
                        self._on_event("CAL_REJECTED", "WARN", 0, {"source": src})
                    else:
                        self._calibrate(src)
                    next_sample = ticks_ms()

                if self.config_request:
                    self.config_request = False
                    self._publish_config()

                if self.stats_request:
                    self.stats_request = False
                    self._on_event("STATS", "INFO", 0, self.engine.stats_dict())

                # 5. Wi-Fi 與 MQTT
                if self.online:
                    if not self.wlan.isconnected():
                        self._go_offline("wifi lost")
                    elif ticks_diff(now, last_check) >= CHECK_MSG_MS:
                        last_check = now
                        try:
                            self.client.check_msg()
                        except OSError as e:
                            self._go_offline("mqtt error {}".format(e))
                else:
                    if self.wlan.isconnected():
                        if ticks_diff(now, last_mqtt_try) >= MQTT_RETRY_MS:
                            last_mqtt_try = now
                            self._connect_mqtt()
                            next_sample = ticks_ms()
                    elif ticks_diff(now, last_wifi_try) >= WIFI_RETRY_MS:
                        last_wifi_try = now
                        self._connect_wifi()

                # 6. 定時狀態與讀取率輸出
                if ticks_diff(now, last_status) >= self.engine.S["status_ms"] or self.status_request:
                    if ticks_diff(now, last_status) >= self.engine.S["status_ms"]:
                        elapsed = ticks_diff(now, period_start)
                        self.last_hz = self.engine.period_samples * 1000.0 / elapsed if elapsed > 0 else 0.0
                        e = self.engine
                        print(format_status_block(
                            self.wlan.isconnected(), self.online, self.broker, self.event_queue,
                            e.state, e.cur_tilt, e.gyro_f, e.cur_dist, e.cur_amag,
                            self.last_hz, e.cnt["skip"], e.cnt["task"], e.alarm_level, self._ts()) + "\n")
                        e.peak_acc = e.peak_gyro = e.peak_amag = 0.0
                        e.period_samples = 0
                        period_start = now
                        last_status = now
                    self.status_request = False
                    self._publish_status()
                elif self.status_dirty:
                    self._publish_status()

                # 7. LED 與 OLED
                self._update_led(now)
                if ticks_diff(now, last_oled) >= OLED_MS:
                    last_oled = now
                    self._draw_oled(now)

                sleep_ms(1)
        finally:
            self.alarm_led.off()
            self.net_led.off()
            self._close_client()
            print("程式結束")


if __name__ == "__main__":
    BoxMonitorApp().run()
