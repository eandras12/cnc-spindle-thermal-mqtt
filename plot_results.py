# Grafikonok és rendszerarchitektúra ábra generálása matplotlib segítségével
# a mért CSV és JSON fájlok alapján.
# Futtatás:
#   python3 plot_results.py

import csv
import json
from pathlib import Path
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch


BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
FIG_DIR = BASE_DIR / "figures"

STATE_NUM = {"NORMAL": 0, "WARNING": 1, "CRITICAL": 2, "SENSOR_FAULT": 3}


def read_csv_rows(filename):
    with open(DATA_DIR / filename, "r", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def draw_architecture():
    """1. ábra: Egyszerű, áttekinthető blokkdiagram (draw.io stílusban)."""
    fig, ax = plt.subplots(figsize=(11.5, 4.8), dpi=200)
    ax.set_xlim(0, 11.5)
    ax.set_ylim(0, 4.8)
    ax.axis("off")

    ax.text(
        5.75, 4.48,
        "CNC főorsó-csapágy hőmérséklet-felügyelet CPS felépítése (MQTT)",
        ha="center", va="center", fontsize=12.5, fontweight="bold", color="#1a202c"
    )

    # Rendszerhatár keret
    boundary = FancyBboxPatch(
        (0.2, 0.35), 11.1, 3.8,
        boxstyle="round,pad=0.08", linewidth=1.2, linestyle="--",
        edgecolor="#64748b", facecolor="#f8fafc"
    )
    ax.add_patch(boundary)
    ax.text(
        0.4, 3.95,
        "Rendszerhatár: nyitott operátori hurok (szimulált szenzor -> MQTT -> műszerfal, PLC beavatkozás nélkül)",
        fontsize=8.8, color="#475569", fontweight="bold"
    )

    boxes = [
        (0.45, 1.15, 2.15, 2.5, "#eef2ff", "#3b82f6", "1. Fizikai folyamat",
         "CNC főorsó-csapágy\n(szimuláció)\n\n- Alap: 55,0 °C\n- Fokozatos melegedés\n- Visszahűlés"),
        (3.0, 1.15, 2.25, 2.5, "#ecfdf5", "#10b981", "2. Jelátalakító réteg",
         "Pt100 modell +\npaho-mqtt publikáló\n\n- Tartomány: 0-120 °C\n- Zaj: σ = 0,8 °C + tüske\n- 2 Hz, JSON üzenet"),
        (5.65, 1.15, 1.85, 2.5, "#fffbeb", "#d97706", "3a. Közvetítő",
         "Helyi MQTT 3.1.1\nTCP Broker\n(127.0.0.1:18830)\n\n- QoS 0 és QoS 1\n- Késleltetés / drop\n  tesztelés"),
        (7.9, 1.15, 1.95, 2.5, "#f5f3ff", "#7c3aed", "3b. Logikai réteg",
         "Feliratkozó monitor\nés állapotgép\n\n- M1: fix 65 / 75 °C\n- M2: vágott átlag +\n  hiszterézis + watchdog"),
        (10.15, 1.15, 0.95, 2.5, "#fef2f2", "#dc2626", "4. Emberi",
         "Operátori\nműszerfal\n\n- Konzol +\n  web HMI\n- Döntés"),
    ]

    for x, y, w, h, bg, ec, title, body in boxes:
        rect = FancyBboxPatch(
            (x, y), w, h, boxstyle="round,pad=0.05",
            linewidth=1.4, edgecolor=ec, facecolor=bg
        )
        ax.add_patch(rect)
        ax.text(x + w / 2, y + h - 0.22, title, ha="center", va="center", fontsize=9.2, fontweight="bold", color="#0f172a")
        ax.plot([x + 0.06, x + w - 0.06], [y + h - 0.42, y + h - 0.42], color=ec, linewidth=0.9)
        ax.text(x + 0.1, y + h - 0.58, body, ha="left", va="top", fontsize=8.1, color="#1e293b", linespacing=1.32)

    arrows = [(2.62, 2.98), (5.27, 5.63), (7.52, 7.88), (9.87, 10.13)]
    for x1, x2 in arrows:
        ax.annotate(
            "", xy=(x2, 2.4), xytext=(x1, 2.4),
            arrowprops=dict(arrowstyle="->", lw=1.6, color="#334155")
        )

    ax.text(
        5.75, 0.68,
        "MQTT topikok:  cnc01/spindle/bearing_temp (2 Hz telemetria)   |   cnc01/spindle/status   |   cnc01/spindle/alarm",
        ha="center", va="center", fontsize=8.6, family="monospace", color="#1e3a5f",
        bbox=dict(boxstyle="round,pad=0.3", facecolor="white", edgecolor="#cbd5e1")
    )

    plt.tight_layout()
    fig.savefig(FIG_DIR / "01_cps_architektura.png", dpi=200)
    plt.close(fig)


def plot_scenario(csv_name, out_name, title_top, thresholds, show_hyst=False):
    rows = read_csv_rows(csv_name)
    t = [float(r["sim_time_s"]) for r in rows]
    raw = [float(r["raw_temp_c"]) for r in rows]
    filt = [float(r["filtered_temp_c"]) for r in rows]
    true_t = [float(r["true_temp_c"]) for r in rows]
    m1 = [STATE_NUM[r["m1_state"]] for r in rows]
    m2 = [STATE_NUM[r["m2_state"]] for r in rows]

    fig, (ax1, ax2) = plt.subplots(
        2, 1, figsize=(10.0, 5.4), dpi=200, sharex=True,
        gridspec_kw={"height_ratios": [2.6, 1.1]}
    )

    ax1.plot(t, true_t, "--", color="#64748b", linewidth=1.3, label="Valós fizikai hőmérséklet")
    ax1.plot(t, raw, color="#f97316", linewidth=1.1, alpha=0.85, label="Nyers Pt100 jel")
    ax1.plot(t, filt, color="#1d4ed8", linewidth=2.0, label="Szűrt jel (M2 vágott átlag)")

    if show_hyst:
        ax1.axhspan(61.4, 63.0, color="#fef08a", alpha=0.45, label="M2 hiszterézis sáv (1,6 °C)")
        ax1.axhspan(69.4, 71.0, color="#fecaca", alpha=0.4)

    for val, lbl, col, ls in thresholds:
        ax1.axhline(val, color=col, linestyle=ls, linewidth=1.1, label=lbl)

    ax1.set_title(title_top, fontsize=11, fontweight="bold")
    ax1.set_ylabel("Hőmérséklet (°C)", fontsize=9.5)
    ax1.grid(True, linestyle=":", alpha=0.6)
    ax1.legend(loc="upper left", fontsize=8, ncol=2)

    ax2.step(t, m1, where="post", color="#dc2626", linestyle="--", linewidth=1.5, label="M1 állapot (statikus)")
    ax2.step(t, m2, where="post", color="#1d4ed8", linewidth=2.0, label="M2 állapot (zajszórás + hiszt.)")
    ax2.set_yticks([0, 1, 2, 3])
    ax2.set_yticklabels(["NORMAL", "WARNING", "CRITICAL", "SENSOR_FAULT"], fontsize=8.5)
    ax2.set_ylim(-0.3, 3.4)
    ax2.set_xlabel("Szimulációs idő (s)", fontsize=9.5)
    ax2.grid(True, linestyle=":", alpha=0.6)
    ax2.legend(loc="upper left", fontsize=8.5, ncol=2)

    plt.tight_layout()
    fig.savefig(FIG_DIR / out_name, dpi=200)
    plt.close(fig)


def plot_qos_metrics(summary):
    t4_loc = summary["tests"]["T4_latency"]["local_0ms"]
    t4_load = summary["tests"]["T4_latency"]["loaded_20_60ms"]
    t5 = summary["tests"]["T5_loss_watchdog"]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.2, 4.3), dpi=200)

    labels = ["Lokális\nQoS 0", "Lokális\nQoS 1", "Terhelt\nQoS 0", "Terhelt\nQoS 1"]
    means = [
        t4_loc["qos0"]["mean_ms"], t4_loc["qos1"]["mean_ms"],
        t4_load["qos0"]["mean_ms"], t4_load["qos1"]["mean_ms"],
    ]
    p99s = [
        t4_loc["qos0"]["p99_ms"], t4_loc["qos1"]["p99_ms"],
        t4_load["qos0"]["p99_ms"], t4_load["qos1"]["p99_ms"],
    ]

    x = list(range(len(labels)))
    w = 0.35
    b1 = ax1.bar([i - w / 2 for i in x], means, width=w, color="#3b82f6", label="Átlag (ms)")
    b2 = ax1.bar([i + w / 2 for i in x], p99s, width=w, color="#f59e0b", label="99. percentilis p99 (ms)")
    ax1.set_xticks(x)
    ax1.set_xticklabels(labels, fontsize=8.8)
    ax1.set_ylabel("Késleltetés (ms)", fontsize=9.5)
    ax1.set_title("A) End-to-end késleltetés (T4 teszt)", fontsize=10.5, fontweight="bold")
    ax1.set_ylim(0, max(p99s) * 1.25)
    ax1.grid(True, axis="y", linestyle=":", alpha=0.6)
    ax1.legend(fontsize=8.5)

    for bar in list(b1) + list(b2):
        h = bar.get_height()
        ax1.text(bar.get_x() + bar.get_width() / 2, h + 1.0, f"{h:.1f}", ha="center", va="bottom", fontsize=8)

    q_labels = ["QoS 0\n(15% hálózati drop)", "QoS 1\n(15% hálózati drop)"]
    deliv = [t5["qos0"]["delivery_pct"], t5["qos1"]["delivery_pct"]]
    bars = ax2.bar(q_labels, deliv, width=0.48, color=["#ef4444", "#16a34a"])
    ax2.set_ylim(0, 118)
    ax2.set_ylabel("Megérkezett üzenetek aránya (%)", fontsize=9.5)
    ax2.set_title("B) Kézbesítési arány 15% csomagvesztésnél (T5a)", fontsize=10.5, fontweight="bold")
    ax2.grid(True, axis="y", linestyle=":", alpha=0.6)

    notes = [
        f"{t5['qos0']['delivery_pct']:.1f}% (elveszett: {t5['qos0']['lost']} db)",
        f"{t5['qos1']['delivery_pct']:.1f}% (újraküldés: {t5['qos1']['retransmissions']} db)",
    ]
    for bar, txt in zip(bars, notes):
        h = bar.get_height()
        ax2.text(bar.get_x() + bar.get_width() / 2, h + 2.5, txt, ha="center", va="bottom", fontsize=8.5, fontweight="bold")

    plt.tight_layout()
    fig.savefig(FIG_DIR / "05_qos_kesleltetes_csomagvesztes.png", dpi=200)
    plt.close(fig)


def main():
    FIG_DIR.mkdir(parents=True, exist_ok=True)
    summary = json.loads((DATA_DIR / "metrics_summary.json").read_text(encoding="utf-8"))

    draw_architecture()

    plot_scenario(
        "t1_normal_emi.csv",
        "02_t1_normal_emi.png",
        "T1 teszt: Normál üzem (55 °C) és 8 db EMI zavartüske hatása",
        [
            (65.0, "M1 statikus WARNING (65,0 °C)", "#dc2626", "--"),
            (63.0, "M2 küszöb (μ₀+10σ = 63,0 °C)", "#1d4ed8", ":"),
        ],
    )

    plot_scenario(
        "t2_overheat.csv",
        "03_t2_tulmelegedes_hiszterezis.png",
        "T2 teszt: Fokozatos túlmelegedés, lehűlés és hiszterézis",
        [
            (75.0, "M1 CRITICAL (75,0 °C)", "#ef4444", "--"),
            (71.0, "M2 CRITICAL (71,0 °C)", "#991b1b", ":"),
            (65.0, "M1 WARNING (65,0 °C)", "#d97706", "--"),
            (63.0, "M2 WARNING (63,0 °C)", "#1d4ed8", ":"),
        ],
        show_hyst=True,
    )

    plot_scenario(
        "t3_saturation.csv",
        "04_t3_szenzortelites.png",
        "T3 teszt: Pt100 vezetékszakadás / telítés (120 °C) elkülönítése",
        [
            (119.5, "Telítési határ (119,5 °C -> SENSOR_FAULT)", "#7c3aed", ":"),
            (75.0, "M1 CRITICAL (75,0 °C)", "#dc2626", "--"),
        ],
    )

    plot_qos_metrics(summary)
    print(f"Ábrák elkészültek (matplotlib): {FIG_DIR}")


if __name__ == "__main__":
    main()
