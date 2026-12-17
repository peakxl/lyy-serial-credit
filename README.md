# Remote credit over a serial port — claw machine (YJSK-XS V2.0 board)

[Español](README.es.md) · **English**

Example of adding plays to a claw machine from a computer (and later from an ESP32) through the mainboard's "Le Yao Yao" (LYY) serial port. It includes a command-line test script and a small web page with a QR code.

> ⚠️ Use it only on your own machines. It does not change the machine's settings and does not use any external platform.

**Test date:** 2026-12-15
**Result:** ✅ A computer can add credits to the machine by sending one frame over the LYY serial port. No relay and no soldering needed.

---

## 1. What was tested

- Machine mainboard: **YJSK-XS V2.0**.
- Port: white 5-pin connector (XH type, 2.54 mm pitch), bottom middle of the board, silkscreened "Le Yao Yao" (LYY) in Chinese characters.
- USB-TTL adapter **CH340** (AZ-Delivery) with the yellow jumper on **5V**.
- Computer: Mac with Python 3 and `pyserial`.

## 2. Wiring

Connector pins, counted **from top to bottom**:

| Pin | Function | Connect to |
|---|---|---|
| 1 | +5 V | **Do NOT connect** |
| 2 | Signal (board RX) | Adapter **TXD** |
| 3 | Signal (board TX) | Adapter **RXD** |
| 4 | GND | Adapter **GND** |
| 5 | **12 V** | **NEVER connect** (it burns the adapter) |

Wire colours used in the test: pin 2 **white**, pin 3 **purple**, pin 4 **blue** (blue = adapter GND, white = TXD, purple = RXD; all confirmed). The three wires run in the same order without crossing: adapter pins **TXD, RXD, GND** go, in order, to board pins **2, 3 and 4**. A flat 3-wire cable works.

Important:
- The adapter's **VCC / 5V / 3V3 pins are not connected**.
- The adapter's **yellow jumper** must be in the **5V** position. Without it the CH340 chip has no power: the LED lights up but the computer does not see the port.
- Do the wiring with the machine **switched off**.
- If the board does not answer, swap the wires on pins 2 and 3. A wrong guess does no harm at these levels.
- Female Dupont connectors sit a bit loose on the XH header. Hold them in place with tape.

## 3. Protocol (summary)

- Serial **38400 baud, 8 data bits, no parity, 1 stop bit**, 5 V TTL.
- Frame: `AA | LEN | INDEX | CMD | DATA… | CHECK | DD`
  - `LEN` = number of bytes of INDEX + CMD + DATA + CHECK
  - `INDEX` = `01` the computer (master), `02` the board
  - `CHECK` = XOR of LEN, INDEX, CMD and every data byte
  - 2-byte values are little-endian.
- The computer is the master for queries and credits. The board sends only two frames on its own: the counters report `13` and the network-status question `19` (see section 7).

| Command | Sent | Board reply |
|---|---|---|
| `01` Link status query | `AA 0B 01 01 00 00 00 00 00 00 00 00 0B DD` | `AA 05 02 01 <2-byte id> CHK DD` |
| `03` Add credit (1 coin) | `AA 08 01 03 <seq> 01 00 01 00 CHK DD` | `AA 04 02 03 01 04 DD` = success (`00` = failure) |

**Sequence number (`seq`):** every new credit uses `seq + 1`, starting at `0x10`. When a credit gets no reply and is resent, it keeps **the same** `seq`, so the board does not count it twice.

## 4. Real results (2026-12-15)

```
Query      TX  AA 0B 01 01 00 00 00 00 00 00 00 00 0B DD
           RX  AA 05 02 01 EB 18 F5 DD        -> valid reply, id 6379
Credit     TX  AA 08 01 03 10 01 00 01 00 1A DD   (seq 0x10)
           RX  AA 04 02 03 01 04 DD           -> SUCCESS, the machine showed +1
Credit     TX  AA 08 01 03 11 01 00 01 00 1B DD   (seq 0x11)
           RX  AA 04 02 03 01 04 DD           -> SUCCESS
Credit     TX  AA 08 01 03 12 01 00 01 00 18 DD   (seq 0x12)
           RX  (no reply)                     -> to be checked
```

Notes:
- While plugging and unplugging wires, a few stray `00` bytes arrived (contact noise). They do no harm.
- The third credit (`seq 0x12`), sent 5 s after the second, got no reply. **To do:** confirm whether the machine counted it; if not, resend it with the same `seq`. It was probably a bad contact. A real application must retry with the same `seq` when there is no reply.
- **QR page** (`qr_credit_server.py`) tested on the real machine on 2026-12-15: the phone scans the QR, taps the button and the machine adds +1.
- **To do:** check that the physical coin acceptor still works normally.

## 5. Using the script

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python lyy_test.py selftest                       # check without hardware
.venv/bin/python lyy_test.py ports                          # find the port (/dev/cu.usbserial-XXXX)
.venv/bin/python lyy_test.py query  /dev/cu.usbserial-XXXX  # does the board answer?
.venv/bin/python lyy_test.py credit /dev/cu.usbserial-XXXX 0x11   # 1 credit, seq 0x11
.venv/bin/python lyy_test.py watch  /dev/cu.usbserial-XXXX 600    # query every 0.5 s; as soon as
                                                                  # the board answers, send 1 credit
```

Adapter loopback test (without the machine): join TXD and RXD with one wire and run `query`. You must read back exactly what was sent.

On Windows the port is called `COM3`, `COM4`, … instead of `/dev/cu.usbserial-XXXX`.

## 6. QR code web page

`qr_credit_server.py` runs a small web page on the computer connected to the machine. A guest scans a QR code with their phone, a page with the **"Añadir 1 partida"** (add 1 play) button opens, and tapping it makes the computer send 1 credit to the machine.

```bash
.venv/bin/python qr_credit_server.py                 # finds the adapter by itself
.venv/bin/python qr_credit_server.py --dry-run       # test without the machine
```

- At start-up the server queries the board, shows whether it answers, and prints the guest page address.
- To view and print the QR, open **http://localhost:8080/qr** on the same computer.
- The phone must be on the **same Wi-Fi network** as the computer.
- The QR link carries a secret code (`?t=...`); without it the page does not work. By default a new one is generated at every start, so the QR must be reprinted. Use `--token MYCODE` to keep it fixed.
- Minimum time between two credits, for all users: `--cooldown 5` (seconds, default).
- Every tap sends 1 coin. If the board does not answer, it is resent up to 2 times with the same `seq`. The last `seq` is saved in `.lyy_seq` so numbering continues after a restart.

## 7. Reading the counters (coins in, dolls out)

The protocol (V1.0.2.2, section 3.6) has a frame that the **board sends by itself**, command `13`. It reports what happened since its previous report:

| Byte | Field |
|---|---|
| `Data[0]` | sequence number (the same number again = resent frame) |
| `Data[1]` | fault code (0 = no fault) |
| `Data[2]` | coins inserted (increment) |
| `Data[3]` | **prizes out (dolls)** (increment) |
| `Data[4]` | revenue (increment) |
| `Data[5-6]` | reserved |

Example: `AA 0A 02 13 10 00 03 01 03 00 00 0A DD` = seq 0x10, no fault, +3 coins, +1 prize, +3 revenue.

The computer must answer `AA 03 01 13 11 DD`. Until it does, the board keeps resending the same frame with the same sequence number. The scripts answer every report, add each sequence number only once, and keep the totals in `.lyy_counters.json`. Every report is also written as one line in `lyy_counters.csv`.

The board can also ask for the box network status (`AA 03 02 19 18 DD`). The scripts answer "signal 31, online" (`AA 05 01 19 1F 00 02 DD`). The PDF table says `LEN 03` for this answer but lists 2 data bytes, so the correct length is `05`.

```bash
.venv/bin/python lyy_test.py counters /dev/cu.usbserial-XXXX   # listen and add up (Ctrl+C to stop)
.venv/bin/python lyy_test.py totals                            # totals and a per-day summary
```

`qr_credit_server.py` does the same in the background while it serves the QR page. See the totals at **http://localhost:8080/stats** on the same computer. Both commands also send the link query every few seconds (`--poll`, 10 s by default), as a real payment box does, in case the board only reports to a box it believes is connected.

**Tested on a real claw machine on 2026-12-17** (board login id 5194, not the YJSK-XS of 15/12). It works:

```
13:57:13  RX AA 0A 02 13 1B 00 02 02 00 00 00 00 DD  -> +2 coins, +2 prizes (held since power-on, sent as soon as a box answered)
14:01:13  RX AA 0A 02 13 1C 00 00 01 00 00 00 06 DD  -> +1 prize, ~10 s after the game
14:03:40  board report seq 0x1F                       -> +1 coin (physical coin)
          TX AA 03 01 13 11 DD after each report; the board did not resend them
```

- The board reports **each prize and each physical coin within seconds**, one report each.
- **QR credits (`03`) are not counted as coins** in this report. Count paid plays on our side (`credits_sent` in `/stats`).
- Revenue was always 0 on this board.
- The counts start **when the computer is connected**. The machine's historical totals cannot be read with this protocol.
- The first time, the board did not answer until TX and RX were swapped.
- This board also sends `AA 04 02 D4 01 D3 DD` every second. Command `D4` is not in the PDF. It is not answered, and nothing seems to break. Untested idea: answer `AA 03 01 D4 D6 DD`.
- Still to do: compare with the counters in the machine's menu.

Live view: `python3 monitor.py` (needs `qr_credit_server.py` running) shows the dolls out, the coins and the latest reports, and beeps when a doll comes out.

## 8. Safety rules

- At most **1 credit per command** (the scripts enforce it).
- Send only commands `01`, `03` and `05`, plus the answers to `13` and `19`. Do **not** use command `06` (set parameters) or any other: they can change the machine's settings.
- Never connect the power pins (1 = 5 V, 5 = 12 V).

## 9. Next step: ESP32 + NFC

An ESP32 can speak the same protocol on a UART at 38400 8N1. The microcontroller only has to:
1. Send query `01` at start-up and check the reply.
2. When a valid NFC tag is read, send frame `03` with 1 coin and a new `seq`.
3. Wait for `AA 04 02 03 01 04 DD`. If it does not arrive within ~1 s, resend with the same `seq`.

⚠️ The board uses **5 V** TTL signals and the ESP32 uses **3.3 V**. Before connecting, add level shifting (a level converter, or a divider on the board TX → ESP32 RX line) and join the grounds (GND). This part has **not** been tested yet.

## Files

| File | What it does |
|---|---|
| `lyy_test.py` | Builds and parses protocol frames; commands `selftest`, `ports`, `listen`, `query`, `params`, `credit`, `watch`, `counters` and `totals` |
| `qr_credit_server.py` | Web server: QR → page with button → 1 credit; also reads the counters (`/stats`) |
| `monitor.py` | Live terminal view of the dolls out and the coins (reads `/stats`) |
| `requirements.txt` | Python dependencies (`pyserial`, `qrcode`) |

## License

MIT. See `LICENSE`.
