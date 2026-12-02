"""電腦端完整模擬與單元測試：驗證 midterm_box_monitor.py 所有進階功能。"""

import csv
import json
import math
import os
import shutil
import sys
import tempfile
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import midterm_box_monitor as M


def make_imu_sample(ax=0.0, ay=0.0, az=1.0, gx=0.0, gy=0.0, gz=0.0, sat_accel=False, sat_gyro=False):
    return {
        "ax": ax, "ay": ay, "az": az,
        "gx": gx, "gy": gy, "gz": gz,
        "temp_c": 26.0,
        "sat_accel": sat_accel,
        "sat_gyro": sat_gyro,
        "sample_ms": 0,
    }


def make_engine(sonar_enabled=False, profile="hand"):
    events = []

    def emitter(kind, lvl, lat_ms, info):
        rec = {"ev": kind, "lvl": lvl, "lat_ms": lat_ms}
        rec.update(info)
        events.append(rec)

    eng = M.BoxMonitorEngine(emitter=emitter, sonar_enabled=sonar_enabled, profile=profile)
    eng.set_calibration((0.0, 0.0, 1.0), (0.0, 0.0, 0.0), base_dist_cm=4.0 if sonar_enabled else None)
    events.clear()
    return eng, events


class TestComplementaryFilter(unittest.TestCase):
    def test_linear_accel_does_not_corrupt_complementary_tilt(self):
        est = M.ComplementaryTiltEstimator(alpha=0.04)
        # 任意貼法校正：例如板子垂直貼在箱側 (g0 = Y 軸)
        est.set_reference((0.0, 1.0, 0.0))
        # 模擬沒有旋轉，但水平加速 0.5g 持續 10 筆 (200 ms)
        for _ in range(10):
            tilt_comp, tilt_acc, _ = est.update(0.5, 1.0, 0.0, 0.0, 0.0, 0.0, 0.02)
        self.assertGreater(tilt_acc, 25.0)
        self.assertLess(tilt_comp, 10.0)

    def test_gyro_integration_tracks_tilt_and_flip(self):
        est = M.ComplementaryTiltEstimator(alpha=0.04)
        est.set_reference((0.0, 0.0, 1.0))
        # 繞 X 軸以 180 deg/s 旋轉 0.75 秒 -> 135 度（模擬翻覆）
        steps = 38
        dt = 0.75 / steps
        for _ in range(steps):
            # 重力方向跟隨旋轉（用 1g 靜止或自由落體時暫停加速融合）
            tilt_comp, _, _ = est.update(0.0, 0.0, 0.0, 180.0, 0.0, 0.0, dt)
        self.assertAlmostEqual(tilt_comp, 135.0, delta=3.0)


class TestDropFlipImpactAndAck(unittest.TestCase):
    def test_short_zero_g_under_60ms_not_drop(self):
        eng, events = make_engine()
        t = 1000
        for _ in range(2):  # 40 ms < 60 ms
            eng.process_imu(make_imu_sample(0.0, 0.0, 0.1), t)
            t += 20
        eng.process_imu(make_imu_sample(0.0, 0.0, 1.0), t)
        self.assertFalse(any(e["ev"] == "DROP" for e in events))

    def test_drop_height_and_landing_peak_without_duplicate_impact(self):
        eng, events = make_engine()
        t = 1000
        # 自由落體 140 ms (0.14s -> h = 0.5*9.81*0.14^2 ≈ 0.096m)
        for _ in range(8):
            eng.process_imu(make_imu_sample(0.0, 0.0, 0.1), t)
            t += 20
        # 落地撞擊峰值 3.2g
        eng.process_imu(make_imu_sample(0.0, 0.0, 3.2), t)
        t += 20
        # 落地視窗 400 ms 內維持靜止
        for _ in range(25):
            eng.process_imu(make_imu_sample(0.0, 0.0, 1.0), t)
            t += 20

        drop_evs = [e for e in events if e["ev"] == "DROP"]
        land_evs = [e for e in events if e["ev"] == "DROP_LANDING"]
        impact_evs = [e for e in events if e["ev"] == "IMPACT"]
        self.assertEqual(len(drop_evs), 1)
        self.assertEqual(drop_evs[0]["lvl"], "CRITICAL")
        self.assertGreaterEqual(drop_evs[0]["lat_ms"], 60)
        self.assertEqual(len(land_evs), 1)
        self.assertAlmostEqual(land_evs[0]["impact_peak_g"], 3.2, delta=0.01)
        self.assertGreater(land_evs[0]["height_m"], 0.07)
        self.assertEqual(len(impact_evs), 0)

        # CRITICAL 在剛停下來前若還在動會被拒；完全靜止回正後可 ACK 且含 held_ms
        ok = eng.ack("BUTTON", now=t)
        self.assertTrue(ok)
        ack_ev = [e for e in events if e["ev"] == "ACK"][-1]
        self.assertEqual(ack_ev["prev_lvl"], "CRITICAL")
        self.assertGreater(ack_ev["held_ms"], 400)

    def test_critical_ack_rejected_while_moving_or_tilted(self):
        eng, events = make_engine()
        t = 1000
        # 繞 X 軸翻轉 135 度（含真實 1g 重力分量），並維持倒立超過 0.5 秒
        for i in range(15):
            ang = math.radians(min(135.0, (i + 1) * 9.0))
            eng.process_imu(make_imu_sample(0.0, math.sin(ang), math.cos(ang), gx=450.0), t)
            t += 20
        for _ in range(30):
            ang = math.radians(135.0)
            eng.process_imu(make_imu_sample(0.0, math.sin(ang), math.cos(ang)), t)
            t += 20
        self.assertEqual(eng.state, "CRITICAL")
        self.assertEqual(eng.alarm_cause, "FLIP")
        # 仍傾斜時 ACK 被拒
        self.assertFalse(eng.ack("MQTT", now=t))
        self.assertEqual(events[-1]["ev"], "ACK_REJECTED")

        # 扶正但還在劇烈晃動 -> CRITICAL 仍拒絕
        eng.tilt_est.set_reference((0.0, 0.0, 1.0))
        eng.process_imu(make_imu_sample(0.0, 0.0, 1.0, gx=120.0), t + 20)
        self.assertFalse(eng.ack("MQTT", now=t + 20))
        self.assertEqual(events[-1]["reason"], "critical still moving")

    def test_impact_escalation_on_saturation(self):
        eng, events = make_engine()
        eng.process_imu(make_imu_sample(0.0, 0.0, 2.8, sat_accel=False), 1000)
        self.assertEqual(eng.alarm_level, "ALARM")
        # 超量程升為 CRITICAL
        eng.process_imu(make_imu_sample(0.0, 0.0, 4.0, sat_accel=True), 1020)
        self.assertEqual(eng.alarm_level, "CRITICAL")
        impact_evs = [e for e in events if e["ev"] == "IMPACT"]
        self.assertEqual(impact_evs[-1]["lvl"], "CRITICAL")


class TestCarryingFlowAndSonar(unittest.TestCase):
    def test_shake_vs_full_carry_flow(self):
        eng, events = make_engine(sonar_enabled=False)
        t = 1000
        # 1. 短暫晃動 300 ms (< 600 ms)
        for _ in range(15):
            eng.process_imu(make_imu_sample(0.0, 0.0, 1.0, gx=60.0), t)
            t += 20
        for _ in range(25):  # 超過 GAP_MS=300
            eng.process_imu(make_imu_sample(0.0, 0.0, 1.0), t)
            t += 20
        self.assertEqual(eng.cnt["shake"], 1)
        self.assertEqual(eng.cnt["task"], 0)
        self.assertEqual(eng.phase, "REST")

        # 2. 完整搬運：REST -> LIFT -> CARRY -> PLACE -> REST
        events.clear()
        phases_seen = set()
        for _ in range(120):  # 2.4 秒（使用不累積傾斜的 Z 軸旋轉模擬搬運動作）
            eng.process_imu(make_imu_sample(0.0, 0.0, 1.25, gz=50.0), t)
            phases_seen.add(eng.phase)
            t += 20
        for _ in range(95):  # 300ms gap + 1500ms still_ms = 1800ms -> 95 筆 = 1900ms
            eng.process_imu(make_imu_sample(0.0, 0.0, 1.0), t)
            phases_seen.add(eng.phase)
            t += 20

        self.assertTrue({"LIFT", "CARRY", "PLACE", "REST"}.issubset(phases_seen))
        self.assertEqual(eng.cnt["task"], 1)
        ev_names = [e["ev"] for e in events]
        self.assertIn("PICK_UP", ev_names)
        self.assertIn("PUT_DOWN", ev_names)
        self.assertIn("TASK_DONE", ev_names)

    def test_sonar_slide_and_hold(self):
        eng, events = make_engine(sonar_enabled=True)
        t = 1000
        # 在桌上推（動作大 1 秒，但超音波距離仍為 4.5 cm < base+5 cm）
        for _ in range(50):
            eng.process_imu(make_imu_sample(0.0, 0.0, 1.25, gz=50.0), t, dist_cm=4.5)
            t += 20
        self.assertEqual(eng.phase, "SLIDE")
        self.assertEqual(eng.cnt["slide"], 1)
        self.assertEqual(eng.cnt["move"], 0)
        for _ in range(25):
            eng.process_imu(make_imu_sample(0.0, 0.0, 1.0), t, dist_cm=4.5)
            t += 20
        self.assertEqual(eng.phase, "REST")

        # 拿起離桌（dist = 25 cm）2.2 秒，再停在空中不動 2 秒 -> 應進 HOLD 而不是 PUT_DOWN
        for _ in range(110):
            eng.process_imu(make_imu_sample(0.0, 0.0, 1.25, gz=50.0), t, dist_cm=25.0)
            t += 20
        for _ in range(100):
            eng.process_imu(make_imu_sample(0.0, 0.0, 1.0), t, dist_cm=25.0)
            t += 20
        self.assertEqual(eng.phase, "HOLD")
        self.assertEqual(eng.cnt["task"], 0)

        # 放回桌面 (dist = 4.2 cm) 靜止 1.6 秒 -> 完成任務
        for _ in range(85):
            eng.process_imu(make_imu_sample(0.0, 0.0, 1.0), t, dist_cm=4.2)
            t += 20
        self.assertEqual(eng.phase, "REST")
        self.assertEqual(eng.cnt["task"], 1)

    def test_carry_timeout_warn(self):
        eng, events = make_engine(sonar_enabled=False)
        eng.set_param("carry_timeout_ms", 5000, source="TEST")
        t = 1000
        for _ in range(270):  # 5.4 秒 > 5 秒
            eng.process_imu(make_imu_sample(0.0, 0.0, 1.25, gz=50.0), t)
            t += 20
        timeouts = [e for e in events if e["ev"] == "CARRY_TIMEOUT"]
        self.assertEqual(len(timeouts), 1)
        self.assertEqual(timeouts[0]["lvl"], "WARN")

    def test_tilt_short_vs_tilt_alarm_and_pick_return(self):
        eng, events = make_engine(sonar_enabled=False)
        t = 1000
        # 短暫傾斜 45 度 1 秒 (< 2000ms) -> 回到正放 -> TILT_SHORT
        ang = math.radians(45.0)
        for _ in range(50):
            eng.process_imu(make_imu_sample(0.0, math.sin(ang), math.cos(ang)), t)
            t += 20
        eng.tilt_est.set_reference((0.0, 0.0, 1.0))
        eng.process_imu(make_imu_sample(0.0, 0.0, 1.0), t)
        t += 20
        self.assertIsNone(eng.alarm_level)
        self.assertEqual(eng.cnt["tilt_short"], 1)

        # 拿起後 1.0 秒就放回 (< carry_ms 2000ms) -> PICK_RETURN
        for _ in range(45):  # 900 ms 動作
            eng.process_imu(make_imu_sample(0.0, 0.0, 1.25, gz=50.0), t)
            t += 20
        for _ in range(95):  # 靜止 1.9 秒 (300 gap + 1500 still_ms)
            eng.process_imu(make_imu_sample(0.0, 0.0, 1.0), t)
            t += 20
        self.assertEqual(eng.cnt["pick_return"], 1)
        self.assertEqual(eng.cnt["task"], 0)

    def test_three_minute_continuous_no_duplicate_or_missed(self):
        eng, events = make_engine(sonar_enabled=False)
        t = 1000

        def step_rest(ms):
            nonlocal t
            for _ in range(ms // 20):
                eng.process_imu(make_imu_sample(0.0, 0.0, 1.0), t)
                t += 20

        def step_move(ms):
            nonlocal t
            for _ in range(ms // 20):
                eng.process_imu(make_imu_sample(0.0, 0.0, 1.25, gz=50.0), t)
                t += 20

        # 3 分鐘連續混合情境（合計 >= 180,000 ms）：
        #   5 次晃動 + 5 次完整搬運 + 3 次傾斜報警與解除 + 靜置補足 3 分鐘
        for _ in range(5):
            step_move(300)
            step_rest(800)
        for _ in range(5):
            step_move(2400)
            step_rest(2200)
        for _ in range(3):
            # 以陀螺儀真實旋轉至 45 度，維持 2.2 秒觸發 TILT ALARM
            for i in range(10):
                ang = math.radians((i + 1) * 4.5)
                eng.process_imu(make_imu_sample(0.0, math.sin(ang), math.cos(ang), gx=225.0), t)
                t += 20
            ang = math.radians(45.0)
            for _ in range(2200 // 20):
                eng.process_imu(make_imu_sample(0.0, math.sin(ang), math.cos(ang)), t)
                t += 20
            # 扶正並靜止
            for i in range(10):
                ang = math.radians(45.0 - (i + 1) * 4.5)
                eng.process_imu(make_imu_sample(0.0, math.sin(ang), math.cos(ang), gx=-225.0), t)
                t += 20
            step_rest(300)
            self.assertTrue(eng.ack("BUTTON", now=t))
            step_rest(400)

        # 靜置補足超過 180 秒 (3 分鐘) 檢查無誤觸
        remaining_ms = max(0, 181000 - t)
        step_rest(remaining_ms)

        self.assertGreaterEqual(t, 180000)
        self.assertEqual(eng.cnt["shake"], 5)
        self.assertEqual(eng.cnt["task"], 5)
        self.assertEqual(eng.cnt["alarm"], 3)
        self.assertEqual(eng.cnt["ack"], 3)
        stats = eng.stats_dict()
        self.assertGreater(stats["lat_max_ms"], 0)


class TestAIClassifierAndFault(unittest.TestCase):
    def test_extract_11_features_and_classify_all_6_labels(self):
        params = M.PROFILES["hand"]

        still_w = [{"amag": 1.0, "acc_dev": 0.01, "gmag": 1.0, "tilt": 1.0} for _ in range(50)]
        f_still = M.extract_features(still_w)
        self.assertEqual(len(f_still), 11)
        self.assertEqual(M.classify(f_still, params)["label"], "still")

        carry_w = [{"amag": 1.15, "acc_dev": 0.15, "gmag": 40.0, "tilt": 8.0} for _ in range(50)]
        self.assertEqual(M.classify(M.extract_features(carry_w), params)["label"], "carry")

        shake_w = [{"amag": 1.02, "acc_dev": 0.02, "gmag": 5.0, "tilt": 2.0} for _ in range(47)]
        shake_w += [{"amag": 1.15, "acc_dev": 0.15, "gmag": 90.0, "tilt": 6.0} for _ in range(3)]
        self.assertEqual(M.classify(M.extract_features(shake_w), params)["label"], "shake")

        tilt_w = [{"amag": 1.0, "acc_dev": 0.01, "gmag": 2.0, "tilt": 42.0} for _ in range(50)]
        self.assertEqual(M.classify(M.extract_features(tilt_w), params)["label"], "tilt")

        impact_w = list(still_w)
        impact_w[10] = {"amag": 2.9, "acc_dev": 1.9, "gmag": 80.0, "tilt": 10.0}
        self.assertEqual(M.classify(M.extract_features(impact_w), params)["label"], "impact")

        drop_w = list(still_w)
        drop_w[5] = {"amag": 0.15, "acc_dev": 0.85, "gmag": 20.0, "tilt": 5.0}
        self.assertEqual(M.classify(M.extract_features(drop_w), params)["label"], "drop")

    def test_sensor_fault_priority_and_recover(self):
        eng, events = make_engine()
        for t in (100, 120, 140):
            eng.process_read_failure("READ_ERROR", t)
        self.assertTrue(eng.fault)
        self.assertEqual(eng.state, "FAULT")
        eng.process_imu(make_imu_sample(), 2140)
        self.assertFalse(eng.fault)
        self.assertIn("SENSOR_RECOVER", [e["ev"] for e in events])


class TestAppIntegrationAndMqttOffline(unittest.TestCase):
    def test_app_commands_last_will_offline_flush_and_rec(self):
        tmpdir = tempfile.mkdtemp()
        old_cwd = os.getcwd()
        orig_modules = {k: sys.modules.get(k) for k in ("machine", "network", "simple", "ssd1306")}
        try:
            os.chdir(tmpdir)

            # Mock machine
            machine_mod = types.ModuleType("machine")

            class FakePin:
                IN = 0
                OUT = 1
                PULL_UP = 2

                def __init__(self, *a, value=0, **kw):
                    self._v = value

                def value(self, v=None):
                    if v is None:
                        return self._v
                    self._v = v

                def on(self):
                    self._v = 1

                def off(self):
                    self._v = 0

            class FakeADC:
                def __init__(self, p):
                    pass

                def read_u16(self):
                    return 32768

            class FakeI2C:
                def __init__(self, *a, **kw):
                    self.reg_reads = 0

                def writeto_mem(self, addr, reg, data):
                    pass

                def readfrom_mem(self, addr, reg, n):
                    if reg == 0x75:
                        return b"\x68"
                    # 14 bytes: ax=0, ay=0, az=8192 (1g), temp=0, gx=gy=gz=0
                    import struct
                    return struct.pack(">hhhhhhh", 0, 0, 8192, 0, 0, 0, 0)

            machine_mod.Pin = FakePin
            machine_mod.ADC = FakeADC
            machine_mod.I2C = FakeI2C
            machine_mod.SoftI2C = FakeI2C
            machine_mod.time_pulse_us = lambda *a: 250
            sys.modules["machine"] = machine_mod

            # Mock network
            net_mod = types.ModuleType("network")
            net_mod.STA_IF = 0
            net_mod.STAT_CONNECTING = 1

            class FakeWLAN:
                def __init__(self, *a):
                    self._conn = True

                def active(self, *a):
                    pass

                def isconnected(self):
                    return self._conn

                def status(self):
                    return 3

                def connect(self, *a):
                    pass

                def disconnect(self):
                    pass

                def ifconfig(self):
                    return ("192.168.1.50",)

            net_mod.WLAN = FakeWLAN
            sys.modules["network"] = net_mod

            # Mock simple.MQTTClient
            simple_mod = types.ModuleType("simple")
            published = []
            will_cfg = {}

            class FakeMQTTClient:
                def __init__(self, cid, server, port=1883, keepalive=60):
                    self.sock = types.SimpleNamespace(close=lambda: None)

                def set_last_will(self, topic, msg, retain=False, qos=0):
                    will_cfg["topic"] = topic
                    will_cfg["msg"] = msg
                    will_cfg["retain"] = retain

                def set_callback(self, cb):
                    self.cb = cb

                def connect(self):
                    pass

                def subscribe(self, t):
                    pass

                def publish(self, topic, msg, retain=False):
                    published.append((topic, msg, retain))

                def check_msg(self):
                    pass

            simple_mod.MQTTClient = FakeMQTTClient
            sys.modules["simple"] = simple_mod

            # Mock ssd1306
            ssd_mod = types.ModuleType("ssd1306")

            class FakeOLED:
                def __init__(self, *a, **kw):
                    pass

                def fill(self, *a):
                    pass

                def text(self, *a):
                    pass

                def show(self):
                    pass

            ssd_mod.SSD1306_I2C = FakeOLED
            sys.modules["ssd1306"] = ssd_mod

            app = M.BoxMonitorApp()
            app.engine.set_calibration((0, 0, 1), (0, 0, 0), base_dist_cm=4.0)

            # 1. 離線時產生事件 -> 存入 box_events.jsonl 且序號遞增
            app._handle_command("SET tilt_th=200")  # 超出範圍 -> SET_REJECTED
            app._handle_command("PROFILE agv")
            self.assertEqual(app.engine.profile, "agv")
            self.assertEqual(app.engine.S["tilt_th"], 20.0)
            self.assertGreaterEqual(app.event_queue, 2)

            # 2. 連線 MQTT -> 設定 Last Will (online=0) + 發布 online=1 + 補傳離線事件 + seq 遞增
            app._connect_mqtt()
            self.assertEqual(will_cfg["topic"], app.T_ONLINE)
            self.assertEqual(will_cfg["msg"], b"0")
            self.assertTrue(will_cfg["retain"])
            self.assertIn((app.T_ONLINE, b"1", True), published)
            self.assertEqual(app.event_queue, 0)

            ev_msgs = [json.loads(m) for t, m, _ in published if t == app.T_EVENT]
            seqs = [e["seq"] for e in ev_msgs]
            self.assertEqual(seqs, sorted(seqs))
            self.assertTrue(any(e["ev"] == "OFFLINE_FLUSH" for e in ev_msgs))

            # 3. REC carry -> 餵入 1 秒樣本 -> dataset.csv -> REC STOP
            app._handle_command("REC carry")
            t = 5000
            for _ in range(55):
                res = app.engine.process_imu(make_imu_sample(0.0, 0.0, 1.15, gz=40.0), t)
                if res is not None:
                    feats, cls = res
                    app._publish_class(cls)
                    app._record_dataset(feats, app.rec_label)
                t += 20
            app._handle_command("REC STOP")
            self.assertTrue(os.path.exists(M.DATASET_FILE))
            with open(M.DATASET_FILE, newline="") as f:
                rows = list(csv.reader(f))
            self.assertEqual(len(rows[0]), 12)  # 11 features + label
            self.assertEqual(rows[1][-1], "carry")
        finally:
            os.chdir(old_cwd)
            for k, v in orig_modules.items():
                if v is None:
                    sys.modules.pop(k, None)
                else:
                    sys.modules[k] = v
            shutil.rmtree(tmpdir, ignore_errors=True)


class TestMqttLogin(unittest.TestCase):
    def _app(self, user, password):
        app = M.BoxMonitorApp.__new__(M.BoxMonitorApp)
        app.port = 1883
        app.mqtt_user = user
        app.mqtt_password = password
        app.broker = "broker.example"
        app.mqtt_ssl = False
        return app

    def test_tls_enabled_sets_ssl_and_hostname(self):
        app = self._app(None, None)
        app.mqtt_ssl = True
        app.port = 8883
        kw = app.mqtt_client_kwargs()
        self.assertTrue(kw["ssl"])
        self.assertEqual(kw["ssl_params"], {"server_hostname": "broker.example"})
        self.assertEqual(kw["port"], 8883)

    def test_ussl_alias_registered_for_new_micropython(self):
        saved = sys.modules.pop("ussl", None)
        try:
            M._ensure_ussl()
            import ssl
            self.assertIs(sys.modules["ussl"], ssl)
        finally:
            sys.modules.pop("ussl", None)
            if saved is not None:
                sys.modules["ussl"] = saved

    def test_no_ssl_keys_by_default(self):
        kw = self._app(None, None).mqtt_client_kwargs()
        self.assertNotIn("ssl", kw)
        self.assertNotIn("ssl_params", kw)

    def test_login_passed_when_configured(self):
        kw = self._app("acct", "pw").mqtt_client_kwargs()
        self.assertEqual(kw["user"], "acct")
        self.assertEqual(kw["password"], "pw")
        self.assertEqual(kw["port"], 1883)

    def test_no_login_keys_when_not_configured(self):
        kw = self._app(None, None).mqtt_client_kwargs()
        self.assertNotIn("user", kw)
        self.assertNotIn("password", kw)


class TestStatusBlock(unittest.TestCase):
    def _block(self, **over):
        args = dict(wifi=True, mqtt=True, broker="b.example", queue=0, state="REST",
                    tilt=0.1, motion=0.4, dist=7.9, amag=1.04, hz=49.0, skip=3,
                    task=2, alarm=None, ts="15:35:09")
        args.update(over)
        return M.format_status_block(**args)

    def test_connection_section_comes_before_data(self):
        text = self._block()
        self.assertLess(text.index("連線狀態"), text.index("偵測數據"))
        self.assertLess(text.index("Wi-Fi"), text.index("傾斜角"))

    def test_each_reading_on_its_own_line(self):
        lines = self._block().split("\n")
        for key in ("狀態", "傾斜角", "動作強度", "距離", "加速度", "取樣率", "搬運次數", "警報"):
            self.assertEqual(sum(1 for l in lines if l.startswith(key)), 1, key)

    def test_offline_shows_queue_and_missing_values(self):
        text = self._block(mqtt=False, queue=6, dist=None, alarm="ALARM")
        self.assertIn("離線", text)
        self.assertIn("暫存 6 筆", text)
        self.assertIn("距離　　：無", text)
        self.assertIn("ALARM", text)

    def test_state_has_chinese_name(self):
        self.assertIn("靜止", self._block(state="REST"))
        self.assertIn("搬運", self._block(state="CARRY"))


class TestStartButtonShortPress(unittest.TestCase):
    def _app(self, alarm_level):
        app = M.BoxMonitorApp.__new__(M.BoxMonitorApp)
        app.engine = types.SimpleNamespace(alarm_level=alarm_level)
        return app

    def test_short_press_acks_when_alarm_active(self):
        self.assertEqual(self._app("ALARM")._short_press_action(), "ack")
        self.assertEqual(self._app("CRITICAL")._short_press_action(), "ack")

    def test_short_press_sets_knob_threshold_when_no_alarm(self):
        self.assertEqual(self._app(None)._short_press_action(), "knob")


class TestChineseDashboardText(unittest.TestCase):
    def test_class_labels_translated_and_unknown_kept(self):
        self.assertEqual(M.class_zh("shake"), "搖晃")
        self.assertEqual(M.class_zh("still"), "靜止")
        self.assertEqual(M.class_zh("weird"), "weird")

    def test_event_line_has_time_and_chinese_name(self):
        line = M.event_zh({"ev": "PICK_UP", "time": "16:42:10", "lvl": "INFO"})
        self.assertEqual(line, "16:42:10 拿起")

    def test_state_event_shows_transition(self):
        line = M.event_zh({"ev": "STATE", "frm": "REST", "to": "LIFT", "time": "16:42:10", "lvl": "INFO"})
        self.assertIn("靜止", line)
        self.assertIn("抬起", line)
        self.assertIn("→", line)

    def test_warning_levels_marked(self):
        self.assertIn("警告", M.event_zh({"ev": "TILT_WARN", "time": "t", "lvl": "WARN"}))
        self.assertIn("嚴重", M.event_zh({"ev": "FLIP", "time": "t", "lvl": "CRITICAL"}))

    def test_unknown_event_falls_back_to_raw_name(self):
        self.assertIn("MYSTERY", M.event_zh({"ev": "MYSTERY", "time": "t", "lvl": "INFO"}))


class TestWifiStuckRecovery(unittest.TestCase):
    class _FakeWlan:
        def __init__(self, status):
            self._status = status
            self.calls = []

        def status(self):
            return self._status

        def active(self, v):
            self.calls.append(("active", v))

        def disconnect(self):
            self.calls.append(("disconnect",))

        def connect(self, ssid, pw):
            self.calls.append(("connect",))

    def _app(self, status, tried_ms):
        app = M.BoxMonitorApp.__new__(M.BoxMonitorApp)
        app.network = types.SimpleNamespace(STAT_CONNECTING=1)
        app.wlan = self._FakeWlan(status)
        app.ssid = "s"
        app.password = "p"
        app.wifi_try_ms = tried_ms
        return app

    def setUp(self):
        self._orig_ticks = M.ticks_ms
        M.ticks_ms = lambda: 100000

    def tearDown(self):
        M.ticks_ms = self._orig_ticks

    def test_wifi_stuck_only_when_connecting_too_long(self):
        self.assertTrue(M.wifi_stuck(True, 0, M.WIFI_STUCK_MS))
        self.assertFalse(M.wifi_stuck(True, 0, M.WIFI_STUCK_MS - 1))
        self.assertFalse(M.wifi_stuck(False, 0, M.WIFI_STUCK_MS * 5))

    def test_connecting_but_not_stuck_does_nothing(self):
        app = self._app(1, 100000 - 1000)
        app._connect_wifi()
        self.assertEqual(app.wlan.calls, [])

    def test_connecting_and_stuck_resets_wifi_then_reconnects(self):
        app = self._app(1, 100000 - M.WIFI_STUCK_MS)
        app._connect_wifi()
        names = [c[0] for c in app.wlan.calls]
        self.assertIn("connect", names)
        self.assertEqual([c for c in app.wlan.calls if c[0] == "active"],
                         [("active", False), ("active", True)])
        self.assertLess(names.index("active"), names.index("connect"))
        self.assertEqual(app.wifi_try_ms, 100000)

    def test_not_connecting_just_connects_and_records_time(self):
        app = self._app(0, None)
        app._connect_wifi()
        self.assertIn(("connect",), app.wlan.calls)
        self.assertEqual(app.wifi_try_ms, 100000)


if __name__ == "__main__":
    unittest.main(verbosity=2)
