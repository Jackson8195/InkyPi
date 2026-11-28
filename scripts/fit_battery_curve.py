#!/usr/bin/env python3
"""Fit the battery curve (Witty Pi Vin -> % charge left) from the Witty Pi log.

The Witty Pi logs "Current Vin=..." on every boot, so every discharge cycle is already
recorded. This script splits the log into cycles (a new one starts when Vin jumps up, i.e.
the battery was recharged), keeps the cycles that started full, ended near empty and ran
almost entirely on scheduled wakes, and for each reading takes

    % left = share of that cycle's wakes still to come

(scheduled wakes in one cycle use about the same energy each). The median % per voltage
step across cycles becomes EMPIRICAL_BATTERY_CURVE in src/utils/uptime_tracker.py.

Usage (on the Pi, or on a copy of the log):
    python3 scripts/fit_battery_curve.py [/home/pi/wittypi/wittyPi.log]
"""
import re
import statistics
import sys
from collections import defaultdict
from datetime import datetime

USB_V = 4.4          # readings above this are on USB/charger power
RECHARGE_JUMP = 0.15 # Vin rising this much between boots = recharged
FULL_V = 4.12        # a cycle must start at or above this
EMPTY_V = 3.50       # ...and end at or below this
MIN_WAKES = 60
MIN_SCHEDULED = 0.9  # share of boots that must be scheduled wakes (button boots can last hours)

LINE = re.compile(r"[\[<](\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)[\]>]\s*(.*)")


def read_boots(path):
    """[(time, vin, scheduled?)] in time order; one entry per logged Vin reading."""
    boots = []
    for line in open(path, encoding="utf-8", errors="replace"):
        m = LINE.match(line)
        if not m:
            continue
        msg = m.group(2)
        v = re.search(r"Vin=([\d.]+)V", msg)
        if v:
            boots.append([datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S"), float(v.group(1)), False])
        elif "System starts up because" in msg and boots:
            boots[-1][2] = "scheduled startup" in msg
    boots.sort(key=lambda b: b[0])
    return boots


def split_cycles(boots):
    cycles, cur = [], []
    for b in boots:
        if b[1] > USB_V or (cur and b[1] - cur[-1][1] > RECHARGE_JUMP):
            if cur:
                cycles.append(cur)
            cur = [] if b[1] > USB_V else [b]
            continue
        cur.append(b)
    if cur:
        cycles.append(cur)
    return cycles


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else "/home/pi/wittypi/wittyPi.log"
    cycles = [c for c in split_cycles(read_boots(path))
              if len(c) >= MIN_WAKES and c[0][1] >= FULL_V and c[-1][1] <= EMPTY_V
              and sum(b[2] for b in c) >= MIN_SCHEDULED * len(c)]
    if not cycles:
        sys.exit("No complete discharge cycles found.")

    print(f"Cycles used: {len(cycles)}")
    for c in cycles:
        print(f"  {c[0][0]:%Y-%m-%d} -> {c[-1][0]:%Y-%m-%d}  {len(c):4d} wakes  "
              f"{c[0][1]:.2f} -> {c[-1][1]:.2f} V")

    by_v = defaultdict(list)
    for c in cycles:
        n = len(c)
        for i, b in enumerate(c):
            by_v[b[1]].append(100 * (n - 1 - i) / (n - 1))

    print(f"\n{'Vin':>5} {'n':>4} {'median':>6} {'p25':>4} {'p75':>4}")
    curve, last = [], -1
    for v in sorted(by_v):
        xs = by_v[v]
        if len(xs) < 3:
            continue
        q = statistics.quantiles(xs, n=4) if len(xs) >= 4 else [min(xs), 0, max(xs)]
        med = statistics.median(xs)
        print(f"{v:5.2f} {len(xs):4d} {med:6.1f} {q[0]:4.0f} {q[2]:4.0f}")
        pct = max(last, round(med))  # keep the curve rising
        curve.append((v, pct))
        last = pct
    curve[0] = (curve[0][0], 0)
    curve[-1] = (curve[-1][0], 100)

    print("\nEMPIRICAL_BATTERY_CURVE = [")
    for v, pct in curve:
        print(f"    ({v:.2f}, {pct}),")
    print("]")


if __name__ == "__main__":
    main()
