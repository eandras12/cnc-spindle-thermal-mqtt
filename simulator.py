# CNC főorsó-csapágy hőmérséklet- és Pt100 szenzorszimulátor (MQTT publikáló).
# Alapállapot: 55.0 °C, Gauss-zaj: sigma = 0.8 °C, mintavétel: 2 Hz,
# tartomány: 0-120 °C (telítés vezetékszakadásnál).

import json
import math
import random
import time
from datetime import datetime, timezone
import paho.mqtt.client as mqtt


def clamp(val, low, high):
    return max(low, min(high, val))


def build_message(cfg, seq, sim_t, measured_c, true_c, is_anom, is_fault, impulse, scenario):
    s_cfg = cfg["sensor"]
    data = {
        "device_id": cfg["device_id"],
        "component": cfg["component"],
        "sensor_type": cfg["sensor_type"],
        "value": round(measured_c, 3),
        "unit": "degC",
        "range_min": s_cfg["min_c"],
        "range_max": s_cfg["max_c"],
        "sigma": s_cfg["sigma_c"],
        "sampling_hz": s_cfg["sampling_hz"],
        "seq": seq,
        "sim_time_s": round(sim_t, 2),
        "ts_mono_ns": time.perf_counter_ns(),
        "ts_iso": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        # A ground_truth rész csak a tesztek utólagos kiértékeléséhez kell,
        # a monitor a riasztási döntésnél nem olvassa ki.
        "ground_truth": {
            "true_temp_c": round(true_c, 3),
            "is_anomaly": is_anom,
            "is_sensor_fault": is_fault,
            "impulse": impulse,
            "scenario": scenario,
        },
    }
    return json.dumps(data)


def generate_t1_normal_emi(cfg, n=120, seed=101):
    """T1: 55 °C körüli normál üzem + Gauss-zaj + 8 db rövid elektromos zavartüske."""
    rng = random.Random(seed)
    base = cfg["sensor"]["baseline_c"]
    sigma = cfg["sensor"]["sigma_c"]
    dt = 1.0 / cfg["sensor"]["sampling_hz"]
    spikes = {14, 29, 43, 58, 72, 87, 101, 113}

    items = []
    for i in range(n):
        t = i * dt
        true_c = base + 0.6 * math.sin(2 * math.pi * t / 30.0)
        meas = true_c + rng.gauss(0.0, sigma)
        imp = False
        if i in spikes:
            meas += rng.uniform(12.5, 18.0)
            imp = True
        meas = clamp(meas, cfg["sensor"]["min_c"], cfg["sensor"]["max_c"])
        items.append((i + 1, t, meas, true_c, False, False, imp, "T1_normal_emi"))
    return items


def generate_t2_overheat(cfg, n=160, seed=202):
    """T2: Fokozatos csapágymelegedés (55 -> 81 °C), majd visszahűlés + 4 db zavartüske."""
    rng = random.Random(seed)
    base = cfg["sensor"]["baseline_c"]
    sigma = cfg["sensor"]["sigma_c"]
    dt = 1.0 / cfg["sensor"]["sampling_hz"]
    spikes = {12, 24, 142, 152}

    items = []
    for i in range(n):
        t = i * dt
        if i < 30:
            true_c = base
        elif i < 100:
            true_c = base + 26.0 * ((i - 30) / 70.0)
        elif i < 120:
            true_c = 81.0
        else:
            true_c = 81.0 - 26.0 * ((i - 120) / 40.0)

        meas = true_c + rng.gauss(0.0, sigma)
        imp = False
        if i in spikes:
            meas += rng.uniform(13.0, 17.5)
            imp = True
        meas = clamp(meas, cfg["sensor"]["min_c"], cfg["sensor"]["max_c"])
        is_anom = true_c >= 63.0
        items.append((i + 1, t, meas, true_c, is_anom, False, imp, "T2_overheat"))
    return items


def generate_t3_saturation(cfg, n=80, seed=303):
    """T3: Pt100 vezetékszakadás / felső telítés (120 °C), majd helyreállás."""
    rng = random.Random(seed)
    base = cfg["sensor"]["baseline_c"]
    sigma = cfg["sensor"]["sigma_c"]
    dt = 1.0 / cfg["sensor"]["sampling_hz"]

    items = []
    for i in range(n):
        t = i * dt
        true_c = base + 0.4 * math.sin(2 * math.pi * t / 20.0)
        if 30 <= i < 55:
            meas = 120.0
            is_fault = True
        else:
            meas = clamp(true_c + rng.gauss(0.0, sigma), 0.0, 120.0)
            is_fault = False
        items.append((i + 1, t, meas, true_c, False, is_fault, False, "T3_saturation"))
    return items


def generate_live_sample(cfg, step_idx, rng):
    """Folyamatos élő demóhoz ismétlődő ciklus (normál -> melegedés -> lehűlés -> telítés)."""
    base = cfg["sensor"]["baseline_c"]
    sigma = cfg["sensor"]["sigma_c"]
    dt = 1.0 / cfg["sensor"]["sampling_hz"]
    c = step_idx % 120
    t = step_idx * dt
    imp = False
    is_fault = False

    if c < 35:
        true_c = base + 0.6 * math.sin(2 * math.pi * c / 20.0)
        meas = true_c + rng.gauss(0.0, sigma)
        if c in (10, 22):
            meas += 15.0
            imp = True
    elif c < 75:
        true_c = base + 24.0 * ((c - 35) / 40.0)
        meas = true_c + rng.gauss(0.0, sigma)
    elif c < 95:
        true_c = 79.0 - 24.0 * ((c - 75) / 20.0)
        meas = true_c + rng.gauss(0.0, sigma)
    elif c < 105:
        true_c = base
        meas = 120.0
        is_fault = True
    else:
        true_c = base
        meas = true_c + rng.gauss(0.0, sigma)

    meas = clamp(meas, cfg["sensor"]["min_c"], cfg["sensor"]["max_c"])
    return (step_idx + 1, t, meas, true_c, true_c >= 63.0, is_fault, imp, "LIVE")


def create_publisher_client(cfg, client_id="cnc-pt100-pub"):
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)
    c.max_inflight_messages_set(500)
    c.connect(cfg["mqtt"]["host"], cfg["mqtt"]["port"], keepalive=30)
    c.loop_start()
    return c


def publish_with_qos(client, topic, payload_str, qos=1, ack_timeout=0.12, max_retries=4):
    """Üzenet publikálása paho-mqtt-vel. QoS 1 esetén ellenőrzi a PUBACK megérkezését,
    és ha csomagvesztés miatt nem jött nyugta, újraküldi."""
    if qos == 0:
        client.publish(topic, payload_str, qos=0)
        return 0

    retries = 0
    for attempt in range(max_retries + 1):
        info = client.publish(topic, payload_str, qos=1)
        try:
            info.wait_for_publish(timeout=ack_timeout)
        except RuntimeError:
            pass
        if info.is_published():
            return retries
        retries += 1
    return retries
