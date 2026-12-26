# Élő demó indítása egyetlen paranccsal:
#   python3 run_demo.py
# vagy gyorsítva:
#   python3 run_demo.py --steps 120 --speed 3.0

import argparse
import json
import random
import time
from pathlib import Path

from broker_helper import SimpleTestBroker
from dashboard import WebDashboard
from monitor import BearingMonitor
from simulator import build_message, create_publisher_client, generate_live_sample, publish_with_qos


def main():
    parser = argparse.ArgumentParser(description="CNC csapágy hőmérséklet MQTT demó")
    parser.add_argument("--steps", type=int, default=120, help="Minták száma")
    parser.add_argument("--speed", type=float, default=1.0, help="Sebességszorzó (1.0 = valós 2 Hz)")
    parser.add_argument("--no-web", action="store_true", help="Webes felület kikapcsolása")
    args = parser.parse_args()

    base_dir = Path(__file__).resolve().parent
    cfg = json.loads((base_dir / "config.json").read_text(encoding="utf-8"))

    broker = SimpleTestBroker(cfg["mqtt"]["host"], cfg["mqtt"]["port"])
    broker.start()
    print(f"[1/4] Helyi MQTT broker elindult ({broker.host}:{broker.port})")

    mon = BearingMonitor(cfg, republish=True)
    mon.start(sub_qos=1)
    print(f"[2/4] Feliratkozó monitor csatlakozott ({cfg['mqtt']['topic_temp']})")

    dash = WebDashboard(cfg, enable_http=(not args.no_web))
    dash.start()
    if not args.no_web:
        print(f"[3/4] Webes műszerfal: http://127.0.0.1:{cfg['web_port']}")

    pub = create_publisher_client(cfg)
    rng = random.Random(42)
    dt = (1.0 / cfg["sensor"]["sampling_hz"]) / max(args.speed, 0.1)

    print("[4/4] Szimulátor indul (leállítás: Ctrl+C)\n")
    print(f"{'Seq':>4} | {'Idő(s)':>6} | {'Nyers(°C)':>9} | {'Szűrt(°C)':>9} | {'M1 (stat)':>10} | {'M2 (szűrt)':>12} | {'Késl.(ms)':>9}")
    print("-" * 76)

    try:
        for i in range(args.steps):
            seq, sim_t, meas, true_c, is_anom, is_fault, imp, scen = generate_live_sample(cfg, i, rng)
            payload = build_message(cfg, seq, sim_t, meas, true_c, is_anom, is_fault, imp, scen)
            publish_with_qos(pub, cfg["mqtt"]["topic_temp"], payload, qos=cfg["mqtt"]["qos"])
            time.sleep(0.03)
            if mon.records:
                r = mon.records[-1]
                print(
                    f"{r['seq']:4d} | {r['sim_time_s']:6.1f} | {r['raw_temp_c']:9.2f} | "
                    f"{r['filtered_temp_c']:9.2f} | {r['m1_state']:>10} | {r['m2_state']:>12} | {r['latency_ms']:9.2f}"
                )
            time.sleep(max(0.0, dt - 0.03))
    except KeyboardInterrupt:
        print("\nLeállítva.")
    finally:
        out_dir = base_dir / "data"
        mon.save_logs(out_dir / "live_demo.csv", out_dir / "live_demo.jsonl")
        broker.stop()
        pub.loop_stop()
        dash.stop()
        mon.stop()
        print(f"Napló elmentve: {out_dir / 'live_demo.csv'}")


if __name__ == "__main__":
    main()
