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
  --dry-run          do not open the serial port, pretend every credit succeeds
"""
import argparse
import glob
import html
import io
import json
import os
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
    """Serialises access to the board; keeps the sequence number across restarts."""

    def __init__(self, port, dry_run=False):
        self.port = port
        self.dry_run = dry_run
        self.lock = threading.Lock()
        self.ser = None
        self.seq = self._load_seq()
        self.total = 0

    def _load_seq(self):
        try:
            with open(SEQ_FILE) as f:
                return int(f.read().strip(), 0) & 0xFF
        except (OSError, ValueError):
            return 0x10

    def _save_seq(self):
        with open(SEQ_FILE, "w") as f:
            f.write(hex(self.seq))

    def _open(self):
        if self.ser is None:
            self.ser = L.open_port(self.port)
            log("serial opened", self.port)
        return self.ser

    def _close(self):
        try:
            if self.ser:
                self.ser.close()
        finally:
            self.ser = None

    def _exchange(self, frame, want_cmd):
        ser = self._open()
        ser.reset_input_buffer()
        ser.write(frame)
        buf = b""
        t0 = time.time()
        while time.time() - t0 < REPLY_TIMEOUT:
            buf += ser.read(64)
            for fr, ok, _ in L.parse(buf):
                if L.is_board_reply(fr, ok, want_cmd):
                    return fr, buf
        return None, buf

    def query(self):
        if self.dry_run:
            return True, "dry-run"
        with self.lock:
            try:
                fr, buf = self._exchange(L.frame_query(), 0x01)
            except Exception as e:  # serial unplugged etc.
                self._close()
                return False, f"serial error: {e}"
        if fr:
            return True, f"board login id {int.from_bytes(fr[4:6], 'little')}"
        return False, f"no reply (RX {L.hexs(buf) or 'nothing'})"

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
                    fr, buf = self._exchange(frame, 0x03)
                except Exception as e:
                    self._close()
                    log("serial error:", e)
                    time.sleep(0.5)
                    continue
                if fr:
                    log("RX", L.hexs(fr))
                    if fr[4] == 0x01:
                        self.total += 1
                        return True, "ok"
                    return False, "board refused the credit"
                log("no reply, RX", L.hexs(buf) or "nothing")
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
                return self._send(200, json.dumps({"ok": ok, "message": msg, "credits": machine.total}),
                                  "application/json")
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
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    serial_port = args.serial
    if not serial_port and not args.dry_run:
        found = sorted(glob.glob("/dev/cu.usbserial*") + glob.glob("/dev/cu.wchusbserial*"))
        if not found:
            sys.exit("No USB serial adapter found. Plug in the CH340 or use --serial / --dry-run.")
        serial_port = found[0]

    token = args.token or secrets.token_urlsafe(6)
    machine = Machine(serial_port, dry_run=args.dry_run)
    ok, msg = machine.query()
    log("machine check:", "OK" if ok else "NOT RESPONDING", "-", msg)

    public_url = f"http://{local_ip()}:{args.port}/?t={token}"
    handler = make_handler(machine, token, args.cooldown, public_url)
    srv = ThreadingHTTPServer(("0.0.0.0", args.port), handler)
    log("guest page :", public_url)
    log("QR code    :", f"http://localhost:{args.port}/qr  (open on this computer)")
    log("cooldown   :", args.cooldown, "s;  Ctrl+C to stop")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        log("stopped; credits sent:", machine.total)


if __name__ == "__main__":
    main()
