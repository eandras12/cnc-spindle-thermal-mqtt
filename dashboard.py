# Egyszerű böngészős + terminálos operátori műszerfal (HMI).
# Feliratkozik az MQTT státusz topikra, és egy alap helyi HTTP oldalon (8088-as port)
# mutatja az aktuális csapágyhőmérsékletet és riasztási állapotot.

import json
import threading
from collections import deque
from http.server import BaseHTTPRequestHandler, HTTPServer
import paho.mqtt.client as mqtt


HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="hu">
<head>
<meta charset="utf-8">
<title>CNC csapágy felügyelet - Műszerfal</title>
<style>
  body { font-family: Arial, sans-serif; background: #f4f6f8; color: #222; margin: 24px; }
  h2 { margin-top: 0; color: #1e3a5f; }
  .cards { display: flex; gap: 14px; margin-bottom: 18px; flex-wrap: wrap; }
  .card { background: #fff; border: 1px solid #d0d7de; border-radius: 6px; padding: 14px 18px; min-width: 180px; }
  .lbl { font-size: 12px; color: #57606a; }
  .val { font-size: 24px; font-weight: bold; margin-top: 6px; }
  .badge { padding: 4px 10px; border-radius: 4px; color: #fff; font-size: 16px; }
  .NORMAL { background: #2da44e; }
  .WARNING { background: #d29922; }
  .CRITICAL { background: #cf222e; }
  .SENSOR_FAULT { background: #8250df; }
  table { width: 100%; border-collapse: collapse; background: #fff; border: 1px solid #d0d7de; }
  th, td { padding: 8px 10px; border-bottom: 1px solid #e1e4e8; font-size: 13px; text-align: left; }
  th { background: #eaeef2; }
</style>
</head>
<body>
  <h2>CNC főorsó-csapágy hőmérséklet felügyelet (MQTT műszerfal)</h2>
  <div class="cards">
    <div class="card"><div class="lbl">Nyers Pt100 jel</div><div class="val" id="raw">-- °C</div></div>
    <div class="card"><div class="lbl">Szűrt hőmérséklet (M2)</div><div class="val" id="filt">-- °C</div></div>
    <div class="card"><div class="lbl">Állapot (M2)</div><div class="val"><span id="st" class="badge NORMAL">NORMAL</span></div></div>
    <div class="card"><div class="lbl">Késleltetés</div><div class="val" id="lat">-- ms</div></div>
  </div>
  <table>
    <thead>
      <tr><th>Seq</th><th>Idő (s)</th><th>Nyers (°C)</th><th>Szűrt (°C)</th><th>M1 (statikus)</th><th>M2 (szűrt)</th><th>Késleltetés (ms)</th></tr>
    </thead>
    <tbody id="tbody"></tbody>
  </table>
<script>
async function poll() {
  try {
    const res = await fetch('/state');
    const d = await res.json();
    if (!d.latest) return;
    document.getElementById('raw').textContent = d.latest.raw_temp_c.toFixed(2) + ' °C';
    document.getElementById('filt').textContent = d.latest.filtered_temp_c.toFixed(2) + ' °C';
    const b = document.getElementById('st');
    b.textContent = d.latest.m2_state;
    b.className = 'badge ' + d.latest.m2_state;
    document.getElementById('lat').textContent = d.latest.latency_ms.toFixed(2) + ' ms';
    document.getElementById('tbody').innerHTML = d.history.slice(-15).reverse().map(r =>
      `<tr><td>${r.seq}</td><td>${r.sim_time_s.toFixed(1)}</td><td>${r.raw_temp_c.toFixed(2)}</td>` +
      `<td>${r.filtered_temp_c.toFixed(2)}</td><td>${r.m1_state}</td><td><b>${r.m2_state}</b></td>` +
      `<td>${r.latency_ms.toFixed(2)}</td></tr>`
    ).join('');
  } catch (e) {}
}
setInterval(poll, 500);
poll();
</script>
</body>
</html>
"""


class WebDashboard:
    def __init__(self, cfg, enable_http=True):
        self.cfg = cfg
        self.enable_http = enable_http
        self.history = deque(maxlen=100)
        self.latest = None
        self.lock = threading.Lock()
        self.httpd = None

        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="cnc-web-hmi")
        self.client.on_message = self._on_msg

    def _on_msg(self, _c, _u, msg):
        d = json.loads(msg.payload.decode("utf-8"))
        with self.lock:
            self.latest = d
            self.history.append(d)

    def start(self):
        m = self.cfg["mqtt"]
        self.client.connect(m["host"], m["port"], keepalive=30)
        self.client.subscribe(m["topic_status"], qos=0)
        self.client.loop_start()

        if self.enable_http:
            parent = self

            class Handler(BaseHTTPRequestHandler):
                def do_GET(self):
                    if self.path == "/state":
                        with parent.lock:
                            out = json.dumps({"latest": parent.latest, "history": list(parent.history)})
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json; charset=utf-8")
                        self.end_headers()
                        self.wfile.write(out.encode("utf-8"))
                    else:
                        self.send_response(200)
                        self.send_header("Content-Type", "text/html; charset=utf-8")
                        self.end_headers()
                        self.wfile.write(HTML_TEMPLATE.encode("utf-8"))

                def log_message(self, _fmt, *_args):
                    pass

            self.httpd = HTTPServer(("127.0.0.1", int(self.cfg["web_port"])), Handler)
            threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def stop(self):
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
        self.client.loop_stop()
        self.client.disconnect()
