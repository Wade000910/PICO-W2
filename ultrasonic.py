from machine import Pin, time_pulse_us
import time

class Ultrasonic:
    def __init__(self, trig, echo):
        self.trig = Pin(trig, Pin.OUT, value=0)
        self.echo = Pin(echo, Pin.IN)
        self.status = "WARMUP"

    def distance(self):
        self.status = "ECHO_HIGH"
        if self.echo.value():
            return None
        self.trig.value(0)
        time.sleep_us(2)
        self.trig.value(1)
        time.sleep_us(10)
        self.trig.value(0)
        duration = time_pulse_us(self.echo, 1, 30000)
        if duration <= 0:
            errors = {-2: "NO_ECHO", -1: "PULSE_TIMEOUT"}
            self.status = errors.get(duration, "INVALID")
            return None
        self.status = "OK"
        return duration / 58.0
