#!/usr/bin/env python3
"""QR code -> add 1 credit to the claw machine over the LYY serial port.

A guest scans the QR code with a phone, the page opens on the local Wi-Fi,
the guest taps the button and this server sends one "cloud credit" frame
(command 0x03, 1 coin) to the mainboard through the USB-TTL adapter.

Requirements: Python 3, pyserial, qrcode   (pip install pyserial qrcode)
The phone must be on the same Wi-Fi network as this computer.

Usage:
  python3 qr_credit_server.py --serial /dev/cu.usbserial-XXXX
  python3 qr_credit_server.py --dry-run          # no machine, for testing the page

Then open http://<this-computer-ip>:8080/qr on the computer and print / show the QR code.

Options:
  --serial PORT      serial port of the CH340 adapter (default: first /dev/cu.usbserial*)
  --port N           HTTP port (default 8080)
  --cooldown S       minimum seconds between two credits, for everyone (default 5)
  --token T          secret put in the QR link; requests without it are refused
                     (default: random, printed at start-up)
  --poll S           send the link query every S seconds, like a real box (default 10, 0 = off)
  --dry-run          do not open the serial port, pretend every credit succeeds

Counters: the board's own reports (command 0x13: coins in, prizes out, revenue) are
acknowledged and added up in .lyy_counters.json, each report is logged in lyy_counters.csv.
See them at http://localhost:8080/stats on this computer, or with "lyy_test.py totals".
"""
import argparse
import glob
import html
import io
import json
import os
import queue
import secrets
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lyy_test as L  # noqa: E402

SEQ_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".lyy_seq")
REPLY_TIMEOUT = 1.0
RETRIES = 2  # resend with the same seq if the board does not answer


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


class Machine:
    """Owns the serial port. A reader thread receives every frame: the board's own
    reports (0x13 counters, 0x19 network query) are answered at once, replies to our
    commands are handed to the request waiting for them. Keeps the credit sequence
    number and the counters across restarts."""

    def __init__(self, port, dry_run=False, poll=10.0):
        self.port = port
        self.dry_run = dry_run
        self.poll = poll
        self.lock = threading.Lock()        # one command/reply exchange at a time
        self.write_lock = threading.Lock()  # one writer at a time (requests + reader thread)
        self.replies = queue.Queue()
        self.ser = None
        self.seq = self._load_seq()
        self.total = 0
        self.counters = L.Counters()
        if not dry_run:
            threading.Thread(target=self._reader, daemon=True).start()
            if poll:
                threading.Thread(target=self._poller, daemon=True).start()

    def _load_seq(self):
        try:
            with open(SEQ_FILE) as f:
                return int(f.read().strip(), 0) & 0xFF
        except (OSError, ValueError):
            return 0x10

    def _save_seq(self):
        with open(SEQ_FILE, "w") as f:
            f.write(hex(self.seq))

    def _send(self, frame):
        with self.write_lock:
            if self.ser is None:
                raise OSError("serial port not open")
            self.ser.write(frame)

    def _reader(self):
        buf = b""
        while True:
            try:
                if self.ser is None:
                    self.ser = L.open_port(self.port)
                    log("serial opened", self.port)
                buf += self.ser.read(64)
            except Exception as e:  # unplugged etc.: retry every 2 s
                if self.ser is not None:
                    log("serial error:", e)
                try:
                    if self.ser:
                        self.ser.close()
                except Exception:
                    pass
                self.ser = None
                buf = b""
                time.sleep(2)
                continue
            frames, buf = L.split_frames(buf)
            for fr in frames:
                try:
                    line = L.handle_board_push(fr, self.counters, self._send)
                except Exception as e:
                    line = f"could not answer board frame {L.hexs(fr)}: {e}"
                if line:
                    log(line)
                elif fr[2] == 0x02 and fr[3] in (0x01, 0x03):
                    self.replies.put(fr)

    def _poller(self):
        """Query the link now and then, like a real payment box does."""
        while True:
            time.sleep(self.poll)
            self.query()

    def _exchange(self, frame, want_cmd):
        while not self.replies.empty():  # drop stale replies
            self.replies.get_nowait()
        self._send(frame)
        deadline = time.time() + REPLY_TIMEOUT
        while True:
            left = deadline - time.time()
            if left <= 0:
                return None
            try:
                fr = self.replies.get(timeout=left)
            except queue.Empty:
                return None
            if fr[3] == want_cmd:
                return fr

    def stats(self):
        s = self.counters.state
        return {k: s[k] for k in ("coins", "prizes", "revenue", "reports", "last_fault", "since", "updated")}

    def query(self):
        if self.dry_run:
            return True, "dry-run"
        with self.lock:
            try:
                fr = self._exchange(L.frame_query(), 0x01)
            except Exception as e:
                return False, f"serial error: {e}"
        if fr:
            return True, f"board login id {int.from_bytes(fr[4:6], 'little')}"
        return False, "no reply"

    def credit(self):
        """Send exactly one coin. Returns (ok, message)."""
        with self.lock:
            self.seq = (self.seq + 1) & 0xFF
            if not self.dry_run:
                self._save_seq()
            frame = L.frame_credit(1, self.seq)
            if self.dry_run:
                self.total += 1
                log(f"DRY-RUN credit seq 0x{self.seq:02X} TX {L.hexs(frame)}")
                return True, "dry-run"
            for attempt in range(1 + RETRIES):
                try:
                    log(f"credit seq 0x{self.seq:02X} try {attempt + 1} TX {L.hexs(frame)}")
                    fr = self._exchange(frame, 0x03)
                except Exception as e:
                    log("serial error:", e)
                    time.sleep(0.5)
                    continue
                if fr:
                    log("RX", L.hexs(fr))
                    if fr[4] == 0x01:
                        self.total += 1
                        return True, "ok"
                    return False, "board refused the credit"
                log("no reply")
            return False, "no reply from the machine"


PAGE = """<!doctype html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Jugar</title>
<style>
 body{margin:0;min-height:100vh;display:flex;flex-direction:column;align-items:center;
      justify-content:center;font-family:system-ui,-apple-system,sans-serif;
      background:linear-gradient(160deg,#ffe4ef,#e3f0ff);color:#222;text-align:center}
 h1{font-size:2rem;margin:0 1rem .5rem}
 p{margin:.3rem 1rem;color:#555}
 button{margin-top:2rem;font-size:1.6rem;padding:1.2rem 2.6rem;border:0;border-radius:999px;
        background:#e6007e;color:#fff;box-shadow:0 6px 18px #e6007e55;cursor:pointer}
 button:disabled{background:#aaa;box-shadow:none}
 #msg{margin-top:1.5rem;font-size:1.2rem;min-height:1.6em}
 .ok{color:#0a7d32}.err{color:#c00}
</style></head><body>
<h1>&#127873; ¡A jugar!</h1>
<p>Pulsa el botón para añadir <b>1 partida</b> a la máquina.</p>
<button id="b">Añadir 1 partida</button>
<div id="msg"></div>
<script>
const b=document.getElementById('b'),m=document.getElementById('msg');
b.onclick=async()=>{
  b.disabled=true;m.className='';m.textContent='Enviando…';
  try{
    const r=await fetch('/api/credit?t=__TOKEN__',{method:'POST'});
    const j=await r.json();
    if(j.ok){m.className='ok';m.textContent='✅ ¡Partida añadida! Ya puedes jugar.';}
    else{m.className='err';m.textContent='⚠️ '+j.message;}
  }catch(e){m.className='err';m.textContent='⚠️ Sin conexión con la máquina.';}
  setTimeout(()=>{b.disabled=false;},__COOLDOWN__*1000);
};
</script></body></html>"""

QR_PAGE = """<!doctype html>
<html lang="es"><head><meta charset="utf-8"><title>Código QR</title>
<style>body{font-family:system-ui,sans-serif;text-align:center;padding:2rem}
svg{width:70vmin;height:70vmin}code{font-size:1.1rem}</style></head><body>
<h1>Escanea para jugar</h1>
__SVG__
<p><code>__URL__</code></p>
<p>El móvil tiene que estar conectado a la misma red Wi-Fi.</p>
</body></html>"""

MESSAGES_ES = {
    "ok": "ok",
    "cooldown": "Espera unos segundos antes de volver a pulsar.",
    "token": "Código QR no válido.",
    "no reply from the machine": "La máquina no responde. Avisa al personal.",
    "board refused the credit": "La máquina ha rechazado la partida.",
}


def local_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))  # no packet is sent
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def qr_svg(text):
    import qrcode
    import qrcode.image.svg
    img = qrcode.make(text, image_factory=qrcode.image.svg.SvgPathImage, box_size=10)
    out = io.BytesIO()
    img.save(out)
    svg = out.getvalue().decode()
    return svg[svg.index("<svg"):]  # drop the XML declaration so it can sit inside HTML


def make_handler(machine, token, cooldown, public_url):
    state = {"last": 0.0}
    state_lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass  # keep the console for credit logs

        def _send(self, code, body, ctype="text/html; charset=utf-8"):
            data = body.encode() if isinstance(body, str) else body
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _json(self, code, ok, message):
            self._send(code, json.dumps({"ok": ok, "message": MESSAGES_ES.get(message, message)}),
                       "application/json")

        def _token_ok(self, q):
            return secrets.compare_digest(q.get("t", [""])[0], token)

        def do_GET(self):
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if u.path == "/":
                if not self._token_ok(q):
                    return self._send(403, "<h1>Código QR no válido</h1>")
                page = PAGE.replace("__TOKEN__", token).replace("__COOLDOWN__", str(cooldown))
                return self._send(200, page)
            if u.path == "/qr" and self.client_address[0] in ("127.0.0.1", "::1", local_ip()):
                page = QR_PAGE.replace("__SVG__", qr_svg(public_url)).replace(
                    "__URL__", html.escape(public_url))
                return self._send(200, page)
            if u.path == "/status" and self._token_ok(q):
                ok, msg = machine.query()
                return self._send(200, json.dumps({"ok": ok, "message": msg, "credits": machine.total,
                                                   "counters": machine.stats()}), "application/json")
            if u.path == "/stats" and self.client_address[0] in ("127.0.0.1", "::1", local_ip()):
                return self._send(200, json.dumps(dict(machine.stats(), credits_sent=machine.total),
                                                  indent=1), "application/json")
            self._send(404, "<h1>404</h1>")

        def do_POST(self):
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if u.path != "/api/credit":
                return self._send(404, "<h1>404</h1>")
            if not self._token_ok(q):
                return self._json(403, False, "token")
            with state_lock:
                now = time.time()
                if now - state["last"] < cooldown:
                    return self._json(429, False, "cooldown")
                state["last"] = now
            ok, msg = machine.credit()
            log(f"credit from {self.client_address[0]}: {'OK' if ok else 'FAILED'} ({msg}), total {machine.total}")
            self._json(200 if ok else 502, ok, msg)

    return Handler


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--serial")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--cooldown", type=float, default=5)
    ap.add_argument("--token", default=None)
    ap.add_argument("--poll", type=float, default=10)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    serial_port = args.serial
    if not serial_port and not args.dry_run:
        found = sorted(glob.glob("/dev/cu.usbserial*") + glob.glob("/dev/cu.wchusbserial*"))
        if not found:
            sys.exit("No USB serial adapter found. Plug in the CH340 or use --serial / --dry-run.")
        serial_port = found[0]

    token = args.token or secrets.token_urlsafe(6)
    machine = Machine(serial_port, dry_run=args.dry_run, poll=args.poll)
    time.sleep(0 if args.dry_run else 0.5)  # let the reader thread open the port
    ok, msg = machine.query()
    log("machine check:", "OK" if ok else "NOT RESPONDING", "-", msg)

    public_url = f"http://{local_ip()}:{args.port}/?t={token}"
    handler = make_handler(machine, token, args.cooldown, public_url)
    srv = ThreadingHTTPServer(("0.0.0.0", args.port), handler)
    log("guest page :", public_url)
    log("QR code    :", f"http://localhost:{args.port}/qr  (open on this computer)")
    log("counters   :", f"http://localhost:{args.port}/stats  (open on this computer)")
    log("cooldown   :", args.cooldown, "s;  Ctrl+C to stop")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        s = machine.stats()
        log("stopped; credits sent:", machine.total, "| board totals:", s["coins"], "coins,",
            s["prizes"], "prizes,", s["revenue"], "revenue")


if __name__ == "__main__":
    main()
