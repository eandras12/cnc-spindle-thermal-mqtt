# Automatizált verifikációs tesztek (T1-T5) futtatása paho-mqtt-vel.
# Futtatás:
#   python3 run_tests.py

import json
import math
import statistics
import time
from pathlib import Path

from broker_helper import SimpleTestBroker
from monitor import BearingMonitor
from simulator import (
    build_message,
    create_publisher_client,
    generate_t1_normal_emi,
    generate_t2_overheat,
    generate_t3_saturation,
    publish_with_qos,
)


BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"


def calc_percentile(vals, p):
    if not vals:
        return 0.0
    s = sorted(vals)
    k = (len(s) - 1) * (p / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return s[int(k)]
    return s[f] * (c - k) + s[c] * (k - f)


def latency_summary(vals):
    if not vals:
        return {"count": 0, "mean_ms": 0.0, "p50_ms": 0.0, "p95_ms": 0.0, "p99_ms": 0.0, "max_ms": 0.0}
    return {
        "count": len(vals),
        "mean_ms": round(statistics.mean(vals), 3),
        "p50_ms": round(calc_percentile(vals, 50), 3),
        "p95_ms": round(calc_percentile(vals, 95), 3),
        "p99_ms": round(calc_percentile(vals, 99), 3),
        "max_ms": round(max(vals), 3),
    }


def send_batch(cfg, pub, mon, items, qos=1, step_sleep=0.008):
    mon.reset()
    topic = cfg["mqtt"]["topic_temp"]
    total_retries = 0
    for seq, sim_t, meas, true_c, is_anom, is_fault, imp, scen in items:
        payload = build_message(cfg, seq, sim_t, meas, true_c, is_anom, is_fault, imp, scen)
        retries = publish_with_qos(pub, topic, payload, qos=qos)
        total_retries += retries
        if step_sleep > 0:
            time.sleep(step_sleep)

    deadline = time.perf_counter() + 2.0
    while time.perf_counter() < deadline and len(mon.records) < len(items):
        time.sleep(0.02)
    return list(mon.records), total_retries


def evaluate_alarms(records):
    normal_rows = [r for r in records if not r["is_anomaly_gt"] and not r["is_sensor_fault_gt"]]
    anom_rows = [r for r in records if r["is_anomaly_gt"]]
    fault_rows = [r for r in records if r["is_sensor_fault_gt"]]

    m1_fp = sum(1 for r in normal_rows if r["m1_state"] in ("WARNING", "CRITICAL"))
    m2_fp = sum(1 for r in normal_rows if r["m2_state"] in ("WARNING", "CRITICAL"))
    m1_tp = sum(1 for r in anom_rows if r["m1_state"] in ("WARNING", "CRITICAL"))
    m2_tp = sum(1 for r in anom_rows if r["m2_state"] in ("WARNING", "CRITICAL"))

    m1_fault_crit = sum(1 for r in fault_rows if r["m1_state"] == "CRITICAL")
    m2_fault_ok = sum(1 for r in fault_rows if r["m2_state"] == "SENSOR_FAULT")

    gt_start = next((r["sim_time_s"] for r in records if r["is_anomaly_gt"]), None)
    m1_first = next((r["sim_time_s"] for r in records if r["is_anomaly_gt"] and r["m1_state"] in ("WARNING", "CRITICAL")), None)
    m2_first = next((r["sim_time_s"] for r in records if r["is_anomaly_gt"] and r["m2_state"] in ("WARNING", "CRITICAL")), None)

    return {
        "n_total": len(records),
        "n_normal": len(normal_rows),
        "n_anomaly": len(anom_rows),
        "n_sensor_fault": len(fault_rows),
        "m1_fp": m1_fp,
        "m1_fpr_pct": round(100.0 * m1_fp / len(normal_rows), 2) if normal_rows else 0.0,
        "m2_fp": m2_fp,
        "m2_fpr_pct": round(100.0 * m2_fp / len(normal_rows), 2) if normal_rows else 0.0,
        "m1_tp": m1_tp,
        "m1_tpr_pct": round(100.0 * m1_tp / len(anom_rows), 2) if anom_rows else None,
        "m2_tp": m2_tp,
        "m2_tpr_pct": round(100.0 * m2_tp / len(anom_rows), 2) if anom_rows else None,
        "m1_fault_as_critical": m1_fault_crit,
        "m2_fault_detected": m2_fault_ok,
        "m2_fault_recall_pct": round(100.0 * m2_fault_ok / len(fault_rows), 2) if fault_rows else None,
        "gt_anomaly_start_s": gt_start,
        "m1_first_alarm_s": m1_first,
        "m2_first_alarm_s": m2_first,
        "m1_delay_s": round(m1_first - gt_start, 2) if (gt_start is not None and m1_first is not None) else None,
        "m2_delay_s": round(m2_first - gt_start, 2) if (gt_start is not None and m2_first is not None) else None,
        "latency": latency_summary([r["latency_ms"] for r in records]),
    }


def main():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    cfg = json.loads((BASE_DIR / "config.json").read_text(encoding="utf-8"))
    cfg["mqtt"]["port"] = 18832  # külön teszt port

    broker = SimpleTestBroker(cfg["mqtt"]["host"], cfg["mqtt"]["port"])
    broker.start()

    mon = BearingMonitor(cfg, client_id="test-sub", republish=False)
    mon.start(sub_qos=1)
    pub = create_publisher_client(cfg, client_id="test-pub")

    results = {"tests": {}}

    try:
        # T1: Normál üzem + 8 db EMI zavartüske
        broker.set_network_faults()
        items1 = generate_t1_normal_emi(cfg, n=120, seed=101)
        recs1, _ = send_batch(cfg, pub, mon, items1, qos=1)
        mon.save_logs(DATA_DIR / "t1_normal_emi.csv", DATA_DIR / "t1_normal_emi.jsonl")
        r1 = evaluate_alarms(recs1)
        r1["m1_transitions"] = mon.m1_transitions
        r1["m2_transitions"] = mon.m2_transitions
        results["tests"]["T1_normal_emi"] = r1
        print(f"[T1] Normál + zavartüskék: M1 FPR={r1['m1_fpr_pct']}% ({r1['m1_fp']} db) | M2 FPR={r1['m2_fpr_pct']}% ({r1['m2_fp']} db)")

        # T2: Fokozatos túlmelegedés + visszahűlés
        items2 = generate_t2_overheat(cfg, n=160, seed=202)
        recs2, _ = send_batch(cfg, pub, mon, items2, qos=1)
        mon.save_logs(DATA_DIR / "t2_overheat.csv", DATA_DIR / "t2_overheat.jsonl")
        r2 = evaluate_alarms(recs2)
        r2["m1_transitions"] = mon.m1_transitions
        r2["m2_transitions"] = mon.m2_transitions
        results["tests"]["T2_overheat"] = r2
        print(
            f"[T2] Túlmelegedés: M1 TPR={r2['m1_tpr_pct']}% átmenet={r2['m1_transitions']} | "
            f"M2 TPR={r2['m2_tpr_pct']}% átmenet={r2['m2_transitions']}"
        )

        # T3: Pt100 szenzortelítés / vezetékszakadás (120 °C)
        items3 = generate_t3_saturation(cfg, n=80, seed=303)
        recs3, _ = send_batch(cfg, pub, mon, items3, qos=1)
        mon.save_logs(DATA_DIR / "t3_saturation.csv", DATA_DIR / "t3_saturation.jsonl")
        r3 = evaluate_alarms(recs3)
        r3["m1_transitions"] = mon.m1_transitions
        r3["m2_transitions"] = mon.m2_transitions
        r3["recovered"] = recs3[-1]["m2_state"] == "NORMAL"
        results["tests"]["T3_saturation"] = r3
        print(
            f"[T3] Szenzortelítés: M1 téves CRITICAL={r3['m1_fault_as_critical']} db | "
            f"M2 SENSOR_FAULT={r3['m2_fault_detected']}/{r3['n_sensor_fault']} ({r3['m2_fault_recall_pct']}%)"
        )

        # T4: Késleltetésmérés (lokális vs. terhelt hálózat, QoS 0 és QoS 1)
        t4 = {}
        for prof, d_ms, j_ms, n_msg, slp in [
            ("local_0ms", 0.0, 0.0, 150, 0.008),
            ("loaded_20_60ms", 20.0, 40.0, 100, 0.075),
        ]:
            t4[prof] = {}
            for qos in (0, 1):
                broker.set_network_faults(delay_ms=d_ms, jitter_ms=j_ms, drop_prob=0.0, seed=400 + qos)
                batch = generate_t1_normal_emi(cfg, n=n_msg, seed=410 + qos)
                recs, _ = send_batch(cfg, pub, mon, batch, qos=qos, step_sleep=slp)
                st = latency_summary([r["latency_ms"] for r in recs])
                st["sent"] = n_msg
                st["received"] = len(recs)
                t4[prof][f"qos{qos}"] = st
                mon.save_logs(DATA_DIR / f"t4_{prof}_qos{qos}.csv", DATA_DIR / f"t4_{prof}_qos{qos}.jsonl")
                print(f"[T4/{prof}/QoS{qos}] átlag={st['mean_ms']} ms, p95={st['p95_ms']} ms, p99={st['p99_ms']} ms")
        results["tests"]["T4_latency"] = t4

        # T5a: 15% csomagvesztés (QoS 0 vs. QoS 1)
        t5 = {}
        for qos in (0, 1):
            broker.set_network_faults(delay_ms=5.0, jitter_ms=5.0, drop_prob=0.15, seed=505)
            batch = generate_t1_normal_emi(cfg, n=120, seed=520 + qos)
            recs, retries = send_batch(cfg, pub, mon, batch, qos=qos, step_sleep=0.025)
            time.sleep(0.25)
            recs = list(mon.records)
            st = latency_summary([r["latency_ms"] for r in recs])
            t5[f"qos{qos}"] = {
                "sent": len(batch),
                "received": len(recs),
                "lost": len(batch) - len(recs),
                "delivery_pct": round(100.0 * len(recs) / len(batch), 2),
                "seq_gaps": sum(r["seq_gap"] for r in recs),
                "retransmissions": retries,
                "broker_dropped": broker.dropped_count,
                "latency": st,
            }
            mon.save_logs(DATA_DIR / f"t5_loss_qos{qos}.csv", DATA_DIR / f"t5_loss_qos{qos}.jsonl")
            print(
                f"[T5a/15% drop/QoS{qos}] megérkezett={len(recs)}/{len(batch)} ({t5[f'qos{qos}']['delivery_pct']}%), "
                f"újraküldés={retries}, p99={st['p99_ms']} ms"
            )

        # T5b: Watchdog teszt (adatkimaradás > 2.5 s)
        broker.set_network_faults()
        init_batch = generate_t1_normal_emi(cfg, n=5, seed=599)
        send_batch(cfg, pub, mon, init_batch, qos=1)
        before_st = mon.m2_state
        time.sleep(2.65)
        triggered, elapsed_s = mon.check_watchdog()
        t5["watchdog"] = {
            "timeout_s": mon.watchdog_sec,
            "elapsed_s": elapsed_s,
            "state_before": before_st,
            "triggered": triggered,
            "state_after": mon.m2_state,
        }
        print(f"[T5b/Watchdog] szünet={elapsed_s} s -> állapot: {before_st} -> {mon.m2_state}")
        results["tests"]["T5_loss_watchdog"] = t5

        out_file = DATA_DIR / "metrics_summary.json"
        out_file.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"\nMérési összesítő mentve: {out_file}")
    finally:
        broker.stop()
        pub.loop_stop()
        mon.stop()


if __name__ == "__main__":
    main()
