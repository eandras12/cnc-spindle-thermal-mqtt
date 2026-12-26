# Egyszerű lokális MQTT 3.1.1 teszt-broker (TCP).
# Arra szolgál, hogy külön Mosquitto szerver telepítése nélkül is fusson a projekt
# paho-mqtt kliensekkel, illetve a teszteknél mesterséges késleltetést és
# csomagvesztést lehessen beállítani localhoston.

import random
import socket
import struct
import threading
import time


def _enc_len(n):
    out = bytearray()
    while True:
        b = n % 128
        n //= 128
        if n > 0:
            b |= 0x80
        out.append(b)
        if n == 0:
            break
    return bytes(out)


def _enc_str(s):
    b = s.encode("utf-8")
    return struct.pack("!H", len(b)) + b


def _dec_str(buf, pos):
    ln = struct.unpack_from("!H", buf, pos)[0]
    pos += 2
    return buf[pos : pos + ln].decode("utf-8", errors="replace"), pos + ln


def _recv_all(sock, n):
    data = bytearray()
    while len(data) < n:
        try:
            chunk = sock.recv(n - len(data))
        except OSError:
            return None
        if not chunk:
            return None
        data.extend(chunk)
    return bytes(data)


def _read_mqtt_packet(sock):
    b0 = _recv_all(sock, 1)
    if not b0:
        return None
    ptype = (b0[0] >> 4) & 0x0F
    flags = b0[0] & 0x0F

    mult = 1
    rem_len = 0
    for _ in range(4):
        bi = _recv_all(sock, 1)
        if not bi:
            return None
        rem_len += (bi[0] & 0x7F) * mult
        if (bi[0] & 0x80) == 0:
            break
        mult *= 128

    body = _recv_all(sock, rem_len) if rem_len > 0 else b""
    if body is None:
        return None
    return ptype, flags, body


def _topic_match(sub, topic):
    if sub == "#" or sub == topic:
        return True
    sp = sub.split("/")
    tp = topic.split("/")
    for i, part in enumerate(sp):
        if part == "#":
            return True
        if i >= len(tp):
            return False
        if part != "+" and part != tp[i]:
            return False
    return len(sp) == len(tp)


class SimpleTestBroker:
    def __init__(self, host="127.0.0.1", port=18830):
        self.host = host
        self.port = port
        self.delay_ms = 0.0
        self.jitter_ms = 0.0
        self.drop_prob = 0.0
        self.rng = random.Random(42)

        self._srv = None
        self._running = False
        self._clients = []  # dict: {sock, lock, subs, next_pid}
        self._lock = threading.Lock()
        self.dropped_count = 0

    def set_network_faults(self, delay_ms=0.0, jitter_ms=0.0, drop_prob=0.0, seed=42):
        self.delay_ms = delay_ms
        self.jitter_ms = jitter_ms
        self.drop_prob = drop_prob
        self.rng = random.Random(seed)
        self.dropped_count = 0

    def start(self):
        if self._running:
            return
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((self.host, self.port))
        s.listen(16)
        s.settimeout(0.3)
        self._srv = s
        self._running = True
        threading.Thread(target=self._accept_loop, daemon=True).start()

    def stop(self):
        self._running = False
        if self._srv:
            try:
                self._srv.close()
            except OSError:
                pass
        with self._lock:
            for c in self._clients:
                try:
                    c["sock"].close()
                except OSError:
                    pass
            self._clients.clear()

    def _accept_loop(self):
        while self._running:
            try:
                conn, _ = self._srv.accept()
            except OSError:
                continue
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            threading.Thread(target=self._client_loop, args=(conn,), daemon=True).start()

    def _send(self, client, data):
        with client["lock"]:
            try:
                client["sock"].sendall(data)
                return True
            except OSError:
                return False

    def _client_loop(self, conn):
        client = {"sock": conn, "lock": threading.Lock(), "subs": [], "next_pid": 1}
        try:
            conn.settimeout(5.0)
            pkt = _read_mqtt_packet(conn)
            if not pkt or pkt[0] != 1:  # CONNECT
                return
            with self._lock:
                self._clients.append(client)
            # CONNACK (sikeres csatlakozás)
            self._send(client, bytes([0x20, 2, 0, 0]))
            conn.settimeout(1.0)

            while self._running:
                pkt = _read_mqtt_packet(conn)
                if pkt is None:
                    try:
                        conn.getpeername()
                    except OSError:
                        break
                    continue

                ptype, flags, body = pkt
                if ptype == 3:  # PUBLISH
                    self._on_publish(client, flags, body)
                elif ptype == 8:  # SUBSCRIBE
                    pid = struct.unpack_from("!H", body, 0)[0]
                    pos = 2
                    granted = []
                    while pos < len(body):
                        t_filter, pos = _dec_str(body, pos)
                        req_qos = min(body[pos] & 0x03, 1)
                        pos += 1
                        client["subs"].append((t_filter, req_qos))
                        granted.append(req_qos)
                    suback_body = struct.pack("!H", pid) + bytes(granted)
                    self._send(client, bytes([0x90]) + _enc_len(len(suback_body)) + suback_body)
                elif ptype == 12:  # PINGREQ
                    self._send(client, bytes([0xD0, 0]))
                elif ptype == 14:  # DISCONNECT
                    break
        finally:
            with self._lock:
                if client in self._clients:
                    self._clients.remove(client)
            try:
                conn.close()
            except OSError:
                pass

    def _on_publish(self, sender, flags, body):
        qos = (flags >> 1) & 0x03
        topic, pos = _dec_str(body, 0)
        pid = None
        if qos > 0:
            pid = struct.unpack_from("!H", body, pos)[0]
            pos += 2
        payload = body[pos:]

        # Hálózati csomagvesztés szimulálása
        if self.drop_prob > 0.0 and self.rng.random() < self.drop_prob:
            self.dropped_count += 1
            return

        # Hálózati késleltetés + jitter szimulálása
        wait_ms = self.delay_ms
        if self.jitter_ms > 0.0:
            wait_ms += self.rng.uniform(0.0, self.jitter_ms)
        if wait_ms > 0.0:
            time.sleep(wait_ms / 1000.0)

        if qos == 1 and pid is not None:
            self._send(sender, bytes([0x40, 2]) + struct.pack("!H", pid))

        with self._lock:
            targets = list(self._clients)

        for target in targets:
            out_qos = None
            for sub_filter, sub_qos in target["subs"]:
                if _topic_match(sub_filter, topic):
                    q = min(qos, sub_qos)
                    if out_qos is None or q > out_qos:
                        out_qos = q
            if out_qos is not None:
                vh = _enc_str(topic)
                if out_qos == 1:
                    out_pid = target["next_pid"]
                    target["next_pid"] = (out_pid % 65535) + 1
                    vh += struct.pack("!H", out_pid)
                hdr = 0x30 | (out_qos << 1)
                frame = bytes([hdr]) + _enc_len(len(vh) + len(payload)) + vh + payload
                self._send(target, frame)


if __name__ == "__main__":
    b = SimpleTestBroker()
    b.start()
    print(f"Helyi MQTT teszt-broker fut: {b.host}:{b.port} (leállítás: Ctrl+C)")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        b.stop()
