import time
from machine import I2C, Pin
import struct

# 初始化 I2C0 (SDA -> GP4, SCL -> GP5)[cite: 2, 10]
i2c = machine.I2C(0, scl=machine.Pin(5), sda=machine.Pin(4), freq=400_000)
MPU_ADDR = 0x68  #[cite: 2, 10]


def mpu6050_init():
  i2c.writeto_mem(MPU_ADDR, 0x6B, b"\x00")  # 喚醒 MPU6050[cite: 7]
  i2c.writeto_mem(MPU_ADDR, 0x19, b"\x07")  # 取樣率 125Hz[cite: 7]
  i2c.writeto_mem(MPU_ADDR, 0x1A, b"\x03")  # 低通濾波器約 44Hz[cite: 7]
  i2c.writeto_mem(MPU_ADDR, 0x1B, b"\x08")  # 陀螺儀 ±500 dps[cite: 6]
  i2c.writeto_mem(MPU_ADDR, 0x1C, b"\x08")  # 加速度 ±4g[cite: 6]


def read_mpu6050():
  data = i2c.readfrom_mem(MPU_ADDR, 0x3B, 14)
  vals = struct.unpack(">hhhhhhh", data)
  ax = vals[0] / 8192.0
  ay = vals[1] / 8192.0
  az = vals[2] / 8192.0
  gx = vals[4] / 65.5
  gy = vals[5] / 65.5
  gz = vals[6] / 65.5
  return ax, ay, az, gx, gy, gz


mpu6050_init()
time.sleep_ms(300)

# 開機取 12 筆靜止基準值（拿穩約 0.6 秒）
n_cal = 12
s_ax = s_ay = s_az = 0.0
for _ in range(n_cal):
  a_x, a_y, a_z, _, _, _ = read_mpu6050()
  s_ax += a_x
  s_ay += a_y
  s_az += a_z
  time.sleep_ms(50)

base_ax = s_ax / n_cal
base_ay = s_ay / n_cal
base_az = s_az / n_cal

# ---- 平衡點參數（可依手感微調） ----
GYRO_SWIPE_TH = 55.0  # 左右角速度門檻 (deg/s)[cite: 5]
AX_SWIPE_TH = 0.32  # 左右水平加速度變化門檻 (g)[cite: 12]
PUSH_TH = 0.42  # 前推 ay 變化門檻 (g)[cite: 12, 13]
UP_TH = 0.35  # 上抬 az 正向變化門檻 (g)[cite: 12, 13]
DOWN_TH = 0.40  # 下甩 az 負向變化門檻 (g)[cite: 12, 13]

COOLDOWN_MS = 750  # 觸發後冷卻時間 (ms)，避免一次揮動連續觸發
last_trigger_time = 0

print("簡報控制器啟動（平衡版）...")

while True:
  ax, ay, az, gx, gy, gz = read_mpu6050()
  current_time = time.ticks_ms()

  if time.ticks_diff(current_time, last_trigger_time) > COOLDOWN_MS:
    dax = ax - base_ax
    day = ay - base_ay
    daz = az - base_az

    # 計算各動作的「超標比例」（> 1.0 代表達到門檻，越大代表越明顯）
    score_next = max(gx / GYRO_SWIPE_TH, dax / AX_SWIPE_TH)
    score_prev = max(-gx / GYRO_SWIPE_TH, -dax / AX_SWIPE_TH)
    score_up = daz / UP_TH
    score_down = -daz / DOWN_TH
    score_start = day / PUSH_TH

    # 只挑出超過 1.0 且分數最高的那一個手勢，避免多個動作同時搶觸發
    candidates = [
        ("CMD_NEXT", score_next),
        ("CMD_PREV", score_prev),
        ("CMD_BLACK", score_up),
        ("CMD_ESC", score_down),
        ("CMD_START", score_start),
    ]

    best_cmd = None
    best_score = 1.0
    for c, sc in candidates:
      if sc > best_score:
        best_score = sc
        best_cmd = c

    if best_cmd is not None:
      print(best_cmd)  #
      last_trigger_time = current_time

  time.sleep(0.01)