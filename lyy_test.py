#!/usr/bin/env python3
"""Remote credit test for a claw-machine mainboard through its "LYY" serial port.

Tested on mainboard YJSK-XS V2.0 (port silkscreened with the LYY / Le Yao Yao label).

Protocol: Le Yao Yao claw machine serial protocol, version V1.0.2.2.
Serial settings: 38400 baud, 8 data bits, no parity, 1 stop bit (TTL 5 V).
Frame: AA | LEN | INDEX | CMD | DATA... | CHECK | DD
  LEN   = number of bytes of INDEX + CMD + DATA + CHECK
  INDEX = 0x01 payment box (this computer), 0x02 mainboard
  CHECK = XOR of LEN, INDEX, CMD and every DATA byte
  WORD values are little-endian.
The computer is the master: the board only answers, it never talks first.

Usage:
  python3 lyy_test.py selftest              # check frame building, no hardware needed
  python3 lyy_test.py ports                 # list serial ports
  python3 lyy_test.py listen PORT [secs]    # only listen and print hex
  python3 lyy_test.py query  PORT           # command 0x01: link status query
  python3 lyy_test.py params PORT           # command 0x05: read terminal parameters
  python3 lyy_test.py credit PORT [seq]     # command 0x03: add 1 credit (seq default 0x10)
  python3 lyy_test.py watch  PORT [secs]    # query every 0.5 s; on the first valid
                                            # board reply, send 1 credit and stop
  python3 lyy_test.py counters PORT [secs]  # read the board's coin / prize (doll) counters:
                                            # answer every 0x13 report, keep running totals
                                            # (secs 0 = run until Ctrl+C)
  python3 lyy_test.py totals                # print the saved totals and a per-day summary

Sequence number (seq): use a new value (+1) for every new credit; when resending
a credit that got no reply, keep the same seq so the board does not count it twice.

Counters (command 0x13, protocol section 3.6): the board sends this frame by itself,
with the coins inserted, prizes given out and revenue since its previous report,
plus a fault code. The box must answer AA 03 01 13 11 DD, otherwise the board resends
the same frame (same seq). A resent frame is acknowledged again but not counted twice.
The board may also ask for the box network status (0x19); we answer "signal 31, online".
"""
import csv
import json
import os
import sys
import time

BAUD = 38400
MAX_COINS = 1  # safety: never more than 1 credit per command
HERE = os.path.dirname(os.path.abspath(__file__))
COUNTERS_FILE = os.path.join(HERE, ".lyy_counters.json")
EVENTS_FILE = os.path.join(HERE, "lyy_counters.csv")


def build(cmd, data=b"", index=0x01):
    body = bytes([index, cmd]) + bytes(data)
    length = len(body) + 1  # + check byte
    chk = length
    for b in body:
        chk ^= b
    return bytes([0xAA, length]) + body + bytes([chk, 0xDD])


def frame_query(device_id=b"\x00" * 8):
    return build(0x01, device_id)


def frame_params():
    return build(0x05)


def frame_credit(coins=1, seq=0x10, amount=None):
    if not 1 <= coins <= MAX_COINS:
        raise ValueError(f"coins must be between 1 and {MAX_COINS}")
    if amount is None:
        amount = coins
    data = bytes([seq & 0xFF]) + coins.to_bytes(2, "little") + amount.to_bytes(2, "little")
    return build(0x03, data)


def frame_counters_ack():
    return build(0x13)  # AA 03 01 13 11 DD


def frame_net_status(signal=31, online=True):
    # The PDF table says LEN 0x03 but lists 2 data bytes; LEN is computed here (0x05).
    return build(0x19, bytes([signal, 0x00 if online else 0x01]))


def counters_data(fr):
    """Fields of a board 0x13 frame (all increments since the previous report)."""
    d = fr[4:-2]
    return {"seq": d[0], "fault": d[1], "coins": d[2], "prizes": d[3], "revenue": d[4]}


class Counters:
    """Running totals from the board's 0x13 reports, saved to disk after every report."""

    FIELDS = ("coins", "prizes", "revenue")

    def __init__(self, path=COUNTERS_FILE, events=EVENTS_FILE):
        self.path, self.events = path, events
        self.state = {"coins": 0, "prizes": 0, "revenue": 0, "reports": 0,
                      "last_seq": None, "last_fault": 0, "since": time.strftime("%Y-%m-%d %H:%M:%S"),
                      "updated": None}
        try:
            with open(path) as f:
                self.state.update(json.load(f))
        except (OSError, ValueError):
            pass

    def add(self, fr):
        """Count one 0x13 frame. Returns (fields, duplicate)."""
        c = counters_data(fr)
        dup = c["seq"] == self.state["last_seq"]
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        if not dup:
            for k in self.FIELDS:
                self.state[k] += c[k]
            self.state.update(reports=self.state["reports"] + 1, last_seq=c["seq"],
                              last_fault=c["fault"], updated=now)
            tmp = self.path + ".tmp"
            with open(tmp, "w") as f:
                json.dump(self.state, f, indent=1)
            os.replace(tmp, self.path)
        new_file = not os.path.exists(self.events)
        with open(self.events, "a", newline="") as f:
            w = csv.writer(f)
            if new_file:
                w.writerow(["time", "seq", "fault", "coins", "prizes", "revenue", "duplicate", "frame"])
            w.writerow([now, c["seq"], c["fault"], c["coins"], c["prizes"], c["revenue"], int(dup), hexs(fr)])
        return c, dup


def handle_board_push(fr, counters, send):
    """Answer a frame the board sent on its own. Returns a log line, or None if not a push."""
    if fr[2] != 0x02:
        return None
    if fr[3] == 0x13 and len(fr) >= 11:
        send(frame_counters_ack())
        c, dup = counters.add(fr)
        s = counters.state
        line = (f"board report seq 0x{c['seq']:02X}: +{c['coins']} coins, +{c['prizes']} prizes, "
                f"+{c['revenue']} revenue" + (f", FAULT {c['fault']}" if c["fault"] else ""))
        if dup:
            return line + " (resent frame, not counted again)"
        return line + f" | totals: {s['coins']} coins, {s['prizes']} prizes, {s['revenue']} revenue"
    if fr[3] == 0x19:
        send(frame_net_status())
        return "board asked for network status; answered signal 31, online"
    return None


def split_frames(buf):
    """Streaming parser: return (valid frames, unparsed rest to keep for the next read)."""
    frames = []
    i = 0
    while i < len(buf):
        if buf[i] != 0xAA:
            i += 1
            continue
        if i + 1 >= len(buf):
            break
        end = i + 2 + buf[i + 1]
        if end >= len(buf):
            break
        fr = buf[i:end + 1]
        chk = fr[1]
        for b in fr[2:-2]:
            chk ^= b
        if fr[-1] == 0xDD and fr[-2] == chk and len(fr) >= 6:
            frames.append(fr)
            i = end + 1
        else:
            i += 1
    return frames, buf[i:]


def hexs(b):
    return " ".join(f"{x:02X}" for x in b)


def parse(buf):
    """Split received bytes into frames; return a list of (frame, ok, note)."""
    out = []
    i = 0
    while i < len(buf):
        if buf[i] != 0xAA or i + 1 >= len(buf):
            i += 1
            continue
        length = buf[i + 1]
        end = i + 2 + length  # index of 0xDD
        if end >= len(buf):
            break
        fr = buf[i:end + 1]
        chk = length
        for b in fr[2:-2]:
            chk ^= b
        ok = fr[-1] == 0xDD and fr[-2] == chk
        note = ""
        if ok and len(fr) >= 5:
            idx, cmd, data = fr[2], fr[3], fr[4:-2]
            who = {1: "host", 2: "board"}.get(idx, f"idx{idx:02X}")
            if cmd == 0x01 and len(data) == 2:
                note = f"{who} link status reply, login id = {int.from_bytes(data, 'little')}"
            elif cmd == 0x03 and len(data) >= 1:
                note = f"{who} credit reply: {'SUCCESS' if data[0] == 1 else 'FAILED'} ({data[0]:02X})"
            elif cmd == 0x13 and idx == 2 and len(data) >= 5:
                c = counters_data(fr)
                note = (f"board counters report seq 0x{c['seq']:02X}: fault {c['fault']}, "
                        f"+{c['coins']} coins, +{c['prizes']} prizes, +{c['revenue']} revenue")
            else:
                note = f"{who} cmd {cmd:02X} data {hexs(data)}"
        out.append((fr, ok, note))
        i = end + 1 if ok else i + 1  # on a bad frame, resync from the next byte
    return out


def is_board_reply(fr, ok, cmd):
    return ok and fr[2] == 0x02 and fr[3] == cmd


def open_port(port):
    import serial  # pip3 install pyserial
    return serial.Serial(port, BAUD, bytesize=8, parity="N", stopbits=1, timeout=0.2)


def read_for(ser, secs, verbose=True):
    buf = b""
    t0 = time.time()
    while time.time() - t0 < secs:
        chunk = ser.read(256)
        if chunk:
            if verbose:
                print(f"[{time.time() - t0:5.2f}s] RX {hexs(chunk)}")
            buf += chunk
    return buf


def print_frames(buf):
    for fr, ok, note in parse(buf):
        print(("OK  " if ok else "BAD ") + hexs(fr) + ("  -> " + note if note else ""))


def send_and_read(ser, frame, secs=1.5):
    ser.reset_input_buffer()
    print(f"TX {hexs(frame)}")
    ser.write(frame)
    buf = read_for(ser, secs)
    if not buf:
        print("No reply. Check: TX/RX swapped? GND connected? jumper on 5V? right port?")
    print_frames(buf)
    return buf


def watch(port, secs):
    q = frame_query()
    t0 = time.time()
    n = 0
    with open_port(port) as ser:
        while time.time() - t0 < secs:
            ser.reset_input_buffer()
            ser.write(q)
            n += 1
            buf = read_for(ser, 0.5, verbose=False)
            if not buf:
                if n % 20 == 0:
                    print(f"{time.strftime('%H:%M:%S')} {n} queries sent, no reply yet")
                continue
            if buf == q:
                print("Received our own frame back (loopback wire?)")
                continue
            print(f"{time.strftime('%H:%M:%S')} RX {hexs(buf)}")
            print_frames(buf)
            if any(is_board_reply(fr, ok, 0x01) for fr, ok, _ in parse(buf)):
                print("Board answered the query. Sending 1 credit in 2 s...")
                time.sleep(2)
                send_and_read(ser, frame_credit(1, 0x10))
                return
    print(f"Time is up: {n} queries, no valid board reply.")


def counters_monitor(port, secs, poll=5.0):
    """Listen for 0x13 reports and acknowledge them. Also sends the link query every
    `poll` seconds, like a real payment box, in case the board only reports to a box
    it believes is connected."""
    counters = Counters()
    s = counters.state
    print(f"Totals so far: {s['coins']} coins, {s['prizes']} prizes, {s['revenue']} revenue "
          f"(since {s['since']}). Waiting for board reports; Ctrl+C to stop.")
    t0 = time.time()
    last_poll = 0.0
    buf = b""
    with open_port(port) as ser:
        def send(frame):
            ser.write(frame)
        try:
            while secs <= 0 or time.time() - t0 < secs:
                if poll and time.time() - last_poll >= poll:
                    send(frame_query())
                    last_poll = time.time()
                buf += ser.read(256)
                frames, buf = split_frames(buf)
                for fr in frames:
                    line = handle_board_push(fr, counters, send)
                    if line:
                        print(time.strftime("%H:%M:%S"), line)
                    elif not (fr[2] == 0x02 and fr[3] == 0x01):  # hide the routine query replies
                        print(time.strftime("%H:%M:%S"), "RX", hexs(fr))
        except KeyboardInterrupt:
            pass
    print(f"Totals: {s['coins']} coins, {s['prizes']} prizes, {s['revenue']} revenue")


def print_totals():
    s = Counters().state
    print(f"Since {s['since']} ({s['reports']} reports, last {s['updated']}):")
    print(f"  coins {s['coins']}   prizes {s['prizes']}   revenue {s['revenue']}   last fault {s['last_fault']}")
    if not os.path.exists(EVENTS_FILE):
        return
    days = {}
    with open(EVENTS_FILE, newline="") as f:
        for row in csv.DictReader(f):
            if row["duplicate"] == "1":
                continue
            d = days.setdefault(row["time"][:10], [0, 0, 0])
            for i, k in enumerate(("coins", "prizes", "revenue")):
                d[i] += int(row[k])
    print("  day          coins  prizes  revenue")
    for day, (c, p, r) in sorted(days.items()):
        print(f"  {day}  {c:5}  {p:6}  {r:7}")


def main():
    a = sys.argv[1:]
    if not a:
        print(__doc__)
        return
    cmd = a[0]
    if cmd == "selftest":
        q = frame_query()
        c = frame_credit()
        print("query ", hexs(q))
        print("credit", hexs(c))
        assert hexs(q) == "AA 0B 01 01 00 00 00 00 00 00 00 00 0B DD", hexs(q)
        assert hexs(c) == "AA 08 01 03 10 01 00 01 00 1A DD", hexs(c)
        # real replies captured from the board on 2026-12-15
        for real in ("AA 05 02 01 EB 18 F5 DD", "AA 04 02 03 01 04 DD"):
            fr, ok, note = parse(bytes.fromhex(real))[0]
            assert ok, real
            print("parse", real, "->", note)
        # counters (0x13): ack from the PDF, and a made-up report: seq 0x10, no fault,
        # 3 coins, 1 prize, 3 revenue, reserved 00 00
        assert hexs(frame_counters_ack()) == "AA 03 01 13 11 DD", hexs(frame_counters_ack())
        rep = build(0x13, bytes([0x10, 0, 3, 1, 3, 0, 0]), index=0x02)
        assert hexs(rep) == "AA 0A 02 13 10 00 03 01 03 00 00 0A DD", hexs(rep)
        print("ack   ", hexs(frame_counters_ack()))
        print("parse", hexs(rep), "->", parse(rep)[0][2])
        frames, rest = split_frames(b"\x00" + rep + rep[:4])
        assert frames == [rep] and rest == rep[:4], (frames, rest)
        print("net   ", hexs(frame_net_status()))
        print("selftest OK")
        return
    if cmd == "totals":
        print_totals()
        return
    if cmd == "ports":
        from serial.tools import list_ports
        for p in list_ports.comports():
            print(p.device, "-", p.description)
        return
    port = a[1]
    if cmd == "listen":
        secs = float(a[2]) if len(a) > 2 else 15
        with open_port(port) as ser:
            print_frames(read_for(ser, secs))
    elif cmd == "query":
        with open_port(port) as ser:
            send_and_read(ser, frame_query())
    elif cmd == "params":
        with open_port(port) as ser:
            send_and_read(ser, frame_params())
    elif cmd == "credit":
        seq = int(a[2], 0) if len(a) > 2 else 0x10
        with open_port(port) as ser:
            send_and_read(ser, frame_credit(1, seq))
    elif cmd == "watch":
        watch(port, float(a[2]) if len(a) > 2 else 600)
    elif cmd == "counters":
        counters_monitor(port, float(a[2]) if len(a) > 2 else 0)
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
