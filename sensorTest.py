from ultrasonic import Ultrasonic
import board_config as C
import time

sensor = Ultrasonic(C.TRIG_PIN, C.ECHO_PIN)

while True:
    d = sensor.distance()
    if d is None:
        print("distance=-- cm, status=" + sensor.status)
    else:
        print("distance=%.1f cm, status=%s" % (d, sensor.status))
    time.sleep_ms(200)
