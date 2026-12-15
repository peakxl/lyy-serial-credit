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

Sequence number (seq): use a new value (+1) for every new credit; when resending
a credit that got no reply, keep the same seq so the board does not count it twice.
"""
import sys
import time

BAUD = 38400
MAX_COINS = 1  # safety: never more than 1 credit per command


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
        print("selftest OK")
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
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
