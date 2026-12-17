#!/usr/bin/env python3
"""Live terminal view of the claw machine counters.

Reads http://localhost:8080/stats from qr_credit_server.py and the report log
lyy_counters.csv. Refreshes every 2 s; rings the terminal bell when a prize comes out.

Usage: python3 monitor.py [--url http://localhost:8080/stats]
"""
import csv
import json
import os
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
CSV = os.path.join(HERE, "lyy_counters.csv")
URL = sys.argv[sys.argv.index("--url") + 1] if "--url" in sys.argv else "http://localhost:8080/stats"


def last_reports(n=12):
    try:
        with open(CSV, newline="") as f:
            rows = [r for r in csv.DictReader(f) if r["duplicate"] != "1"]
    except OSError:
        return []
    return rows[-n:]


def main():
    prev = None
    while True:
        try:
            s = json.load(urllib.request.urlopen(URL, timeout=2))
            err = None
        except Exception as e:
            s, err = None, e
        out = ["\033[2J\033[H", f"\033[1m FunGrip claw machine \033[0m  {time.strftime('%H:%M:%S')}\n"]
        if s:
            out.append(f"  \033[1;35mDOLLS OUT   {s['prizes']:>5}\033[0m")
            out.append(f"  coins in    {s['coins']:>5}")
            out.append(f"  QR credits  {s['credits_sent']:>5}   (this server run)")
            out.append(f"  fault       {s['last_fault']:>5}")
            out.append(f"\n  since {s['since']}, last report {s['updated']}\n")
            if prev is not None and s["prizes"] > prev:
                out.insert(1, f"\a\033[1;42m  +{s['prizes'] - prev} DOLL OUT!  \033[0m\n")
            prev = s["prizes"]
        else:
            out.append(f"  \033[31mserver not reachable ({err})\033[0m\n")
        out.append("  time                 coins  dolls  fault")
        for r in reversed(last_reports()):
            out.append(f"  {r['time']}  {r['coins']:>5}  {r['prizes']:>5}  {r['fault']:>5}")
        print("\n".join(out), flush=True)
        time.sleep(2)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
