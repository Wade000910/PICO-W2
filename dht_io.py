"""DHT11 共用讀取模組：使用韌體提供的 dht，不自行處理微秒時序。
公開介面：DHTSensor(pin, interval_ms=2000)、read()、status。
read() 成功回傳字典，尚未到量測時間或失敗時回傳 None。
此模組仍為同步量測，沒有宣稱非阻塞或硬即時。
"""
from machine import Pin
import dht
import time

class DHTSensor:
    def __init__(self, pin, interval_ms=2000):
        if interval_ms < 2000:
            raise ValueError("本 LAB 的 DHT11 量測間隔至少 2000 ms")
        self.device = dht.DHT11(Pin(pin))
        self.interval_ms = interval_ms
        self.last_attempt = time.ticks_ms()
        self.attempted = False
        self.status = "WARMUP"

    def read(self):
        now = time.ticks_ms()
        # 啟動後先等待，後續也限制量測頻率，失敗時不立刻連續重試。
        if time.ticks_diff(now, self.last_attempt) < self.interval_ms:
            self.status = "WAIT" if self.attempted else "WARMUP"
            return None
        self.last_attempt = now
        self.attempted = True
        try:
            self.device.measure()        # 更新這次的溫度與相對溼度
            temperature = self.device.temperature()
            humidity = self.device.humidity()
        except OSError:
            self.status = "READ_ERROR"    # 驅動回報通訊或檢查碼錯誤
            return None
        self.status = "OK"
        return {"temp_c": temperature, "humidity_rh": humidity,
                "sample_ms": time.ticks_ms()}
