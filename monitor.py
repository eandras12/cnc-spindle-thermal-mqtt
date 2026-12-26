# Feliratkozó feldolgozó és állapotgép (paho-mqtt).
# Két módszert hasonlít össze ugyanazon a beérkező hőmérséklet-adatfolyamon:
# - M1: szűretlen statikus küszöb (65 °C WARNING, 75 °C CRITICAL)
# - M2: 5 mintás vágott átlag (min és max eldobva) + zajszórás alapú küszöb
#       (mu0 + k*sigma) + hiszterézis + SENSOR_FAULT detektálás

import csv
import json
import threading
import time
from collections import deque
from pathlib import Path
import paho.mqtt.client as mqtt


class BearingMonitor:
    def __init__(self, cfg, client_id="cnc-monitor-sub", republish=True):
        self.cfg = cfg
        self.republish = republish
        th = cfg["thresholds"]
        sn = cfg["sensor"]

        self.mu0 = sn["baseline_c"]
        self.sigma = sn["sigma_c"]
        self.sat_low = th["sat_low_c"]
        self.sat_high = th["sat_high_c"]
        self.watchdog_sec = th["watchdog_sec"]

        # M1 statikus határok
        self.m1_warn = th["static_warn_c"]
        self.m1_crit = th["static_crit_c"]

        # M2 küszöbök és hiszterézis:
        # WARNING be: 55 + 10*0.8 = 63.0 °C, ki: 61.4 °C
        # CRITICAL be: 55 + 20*0.8 = 71.0 °C, ki: 69.4 °C
        self.win_size = th["window_size"]
        self.m2_warn_on = self.mu0 + th["k_warn"] * self.sigma
        self.m2_crit_on = self.mu0 + th["k_crit"] * self.sigma
        hyst = th["hysteresis_sigma"] * self.sigma
        self.m2_warn_off = self.m2_warn_on - hyst
        self.m2_crit_off = self.m2_crit_on - hyst

        self.lock = threading.Lock()
        self.reset()

        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)
        self.client.on_message = self._on_message

    def reset(self):
        with self.lock:
            self.window = deque(maxlen=self.win_size)
            self.sat_streak = 0
            self.m1_state = "NORMAL"
            self.m2_state = "NORMAL"
            self.m1_transitions = 0
            self.m2_transitions = 0
            self.last_seq = None
            self.seen_seqs = set()
            self.last_rx_time = time.perf_counter()
            self.records = []

    def start(self, sub_qos=1):
        m = self.cfg["mqtt"]
        self.client.connect(m["host"], m["port"], keepalive=30)
        self.client.subscribe(m["topic_temp"], qos=sub_qos)
        self.client.loop_start()
        time.sleep(0.05)

    def stop(self):
        self.client.loop_stop()
        self.client.disconnect()

    def _trimmed_mean(self, val):
        self.window.append(val)
        s = sorted(self.window)
        # Ha már van legalább 3 elem, eldobjuk a legkisebbet és a legnagyobbat
        if len(s) >= 3:
            mid = s[1:-1]
            return sum(mid) / len(mid)
        return sum(s) / len(s)

    def _step_m1(self, raw_c):
        if raw_c >= self.m1_crit:
            return "CRITICAL"
        if raw_c >= self.m1_warn:
            return "WARNING"
        return "NORMAL"

    def _step_m2(self, raw_c, filt_c):
        # Szenzortelítés / szakadás ellenőrzése (legalább 2 egymást követő minta)
        if raw_c <= self.sat_low or raw_c >= self.sat_high:
            self.sat_streak += 1
        else:
            self.sat_streak = 0

        if self.sat_streak >= 2:
            return "SENSOR_FAULT"

        cur = self.m2_state
        if cur == "SENSOR_FAULT":
            cur = "NORMAL"

        if cur == "NORMAL":
            if filt_c >= self.m2_crit_on:
                return "CRITICAL"
            if filt_c >= self.m2_warn_on:
                return "WARNING"
            return "NORMAL"

        if cur == "WARNING":
            if filt_c >= self.m2_crit_on:
                return "CRITICAL"
            if filt_c < self.m2_warn_off:
                return "NORMAL"
            return "WARNING"

        if cur == "CRITICAL":
            if filt_c < self.m2_warn_off:
                return "NORMAL"
            if filt_c < self.m2_crit_off:
                return "WARNING"
            return "CRITICAL"

        return "NORMAL"

    def _on_message(self, _client, _userdata, msg):
        now_ns = time.perf_counter_ns()
        data = json.loads(msg.payload.decode("utf-8"))
        seq = int(data["seq"])
        raw_c = float(data["value"])
        ts_sent_ns = int(data.get("ts_mono_ns", now_ns))
        latency_ms = (now_ns - ts_sent_ns) / 1_000_000.0
        gt = data.get("ground_truth", {})

        with self.lock:
            # QoS 1 újraküldésnél előfordulhat duplikált üzenet, ezt kiszűrjük
            if seq in self.seen_seqs:
                return
            self.seen_seqs.add(seq)

            gap = 0
            if self.last_seq is not None and seq > self.last_seq + 1:
                gap = seq - self.last_seq - 1
            self.last_seq = seq
            self.last_rx_time = time.perf_counter()

            # Telített értéket nem rakunk be a mozgóablakba, hogy ne rontsa el az átlagot
            if raw_c <= self.sat_low or raw_c >= self.sat_high:
                filt_c = sum(self.window) / len(self.window) if self.window else self.mu0
            else:
                filt_c = self._trimmed_mean(raw_c)

            prev_m2 = self.m2_state
            new_m1 = self._step_m1(raw_c)
            new_m2 = self._step_m2(raw_c, filt_c)

            if new_m1 != self.m1_state:
                self.m1_transitions += 1
                self.m1_state = new_m1
            if new_m2 != self.m2_state:
                self.m2_transitions += 1
                self.m2_state = new_m2

            rec = {
                "seq": seq,
                "scenario": gt.get("scenario", ""),
                "sim_time_s": float(data.get("sim_time_s", 0.0)),
                "raw_temp_c": round(raw_c, 3),
                "filtered_temp_c": round(filt_c, 3),
                "true_temp_c": float(gt.get("true_temp_c", raw_c)),
                "is_anomaly_gt": bool(gt.get("is_anomaly", False)),
                "is_sensor_fault_gt": bool(gt.get("is_sensor_fault", False)),
                "impulse": bool(gt.get("impulse", False)),
                "m1_state": self.m1_state,
                "m2_state": self.m2_state,
                "latency_ms": round(latency_ms, 3),
                "seq_gap": gap,
                "qos": msg.qos,
                "ts_iso": data.get("ts_iso", ""),
            }
            self.records.append(rec)

        if self.republish:
            m = self.cfg["mqtt"]
            self.client.publish(m["topic_status"], json.dumps(rec), qos=0)
            if rec["m2_state"] != prev_m2 and rec["m2_state"] != "NORMAL":
                alarm = {
                    "seq": seq,
                    "prev_state": prev_m2,
                    "new_state": rec["m2_state"],
                    "filtered_temp_c": rec["filtered_temp_c"],
                    "latency_ms": rec["latency_ms"],
                }
                self.client.publish(m["topic_alarm"], json.dumps(alarm), qos=0)

    def check_watchdog(self):
        with self.lock:
            elapsed = time.perf_counter() - self.last_rx_time
            if elapsed > self.watchdog_sec:
                if self.m2_state != "SENSOR_FAULT":
                    self.m2_transitions += 1
                    self.m2_state = "SENSOR_FAULT"
                return True, round(elapsed, 3)
            return False, round(elapsed, 3)

    def save_logs(self, csv_file, jsonl_file):
        Path(csv_file).parent.mkdir(parents=True, exist_ok=True)
        with self.lock:
            rows = list(self.records)
        if not rows:
            return
        with open(csv_file, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
        with open(jsonl_file, "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
