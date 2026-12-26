# CNC Spindle Thermal Monitoring & MQTT Verification

Solo Industry 4.0 cyber-physical monitoring prototype (`Python`, `paho-mqtt`, MQTT 3.1.1, NIST CPS framework, local web HMI) verifying noise-robust alarm logic for a simulated CNC spindle bearing (Pt100 sensor @ 2 Hz).

## Key Verification Results

Compared a baseline raw static threshold (`M1`: 65 °C / 75 °C) against a 5-sample trimmed moving average with `μ0 + k·σ` noise-adaptive threshold and `2σ` hysteresis (`M2`) across five test scenarios (`T1`–`T5`):

- **EMI False-Positive Rejection (`T1`):** Reduced false-positive alarm rate from **6.67%** (8 false alarms) to **0.00%**.
- **State Chatter Reduction (`T2`):** Cut threshold state transitions from **12** to **4** while triggering **1.0 s faster** than the raw 65 °C threshold.
- **Sensor Fault Watchdog (`T3`):** Detected sensor saturation / freeze in **2.66 s** (`SENSOR_FAULT`).
- **MQTT QoS under 15% Packet Loss (`T5`):** QoS 1 delivered **100%** of telemetry packets with **64.05 ms p99 latency**.

![CPS Architecture](figures/01_cps_architektura.png)
![EMI False-Positive Comparison](figures/02_t1_normal_emi.png)

## Repository Structure

- `broker_helper.py` — Lightweight local MQTT 3.1.1 test broker with configurable latency and packet-loss injection (no external Mosquitto installation required).
- `simulator.py` — Simulated CNC spindle bearing thermal model and Pt100 publisher (`2 Hz`, JSON payloads).
- `monitor.py` — Subscriber, trimmed moving-average filter, hysteresis state machine (`NORMAL`, `WARNING`, `CRITICAL`, `SENSOR_FAULT`), and CSV/JSONL logger.
- `dashboard.py` — Local web HMI (`http://127.0.0.1:8088`) and terminal telemetry view.
- `run_demo.py` — Launches broker, monitor, dashboard, and simulator in one command.
- `run_tests.py` — Executes the `T1`–`T5` verification suite and writes `data/metrics_summary.json`.
- `plot_results.py` — Generates the `figures/*.png` verification plots.

## Quickstart

Requires **Python 3.10+**.

```bash
pip install -r requirements.txt

# 1. Run live demo + web HMI (http://127.0.0.1:8088)
python3 run_demo.py

# 2. Run T1–T5 verification suite
python3 run_tests.py

# 3. Regenerate plots
python3 plot_results.py
```

## License

MIT License — see [LICENSE](LICENSE).
