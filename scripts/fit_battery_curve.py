#!/usr/bin/env python3
"""Fit the battery curve (Witty Pi Vin -> % charge left) from the Witty Pi log.

The Witty Pi logs "Current Vin=..." on every boot, so every discharge cycle is already
recorded, and so is each low-voltage cutoff ("input voltge is too low", the Witty Pi
cuts power when Vin sags below its threshold, 3.3 V here). That cutoff is the real
"empty". This script splits the log into cycles (a new one starts when Vin jumps up, i.e.
the battery was recharged), keeps the cycles that started full, ran down to a cutoff and
ran almost entirely on scheduled wakes, and for each reading before the first cutoff takes

    % left = share of that cycle's wakes (before the cutoff) still to come

(scheduled wakes in one cycle use about the same energy each). Cycles you recharged
before a cutoff are left out: their true remaining charge is unknown.

The curve is deliberately conservative near empty: below CAUTIOUS_BELOW_V it takes the
25th percentile (the amount left in the worse quarter of cycles) instead of the median,
because the voltage at boot stays on a low plateau and gives little warning: in cold
weather the Pi has died with its last boot reading 3.57 V. Above that it uses the median. The result becomes EMPIRICAL_BATTERY_CURVE in
src/utils/uptime_tracker.py; pass --median for the typical (median) curve instead.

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
MIN_WAKES = 60
CAUTIOUS_BELOW_V = 3.70  # use the 25th percentile below this, the median above
MIN_SCHEDULED = 0.9  # share of boots that must be scheduled wakes (button boots can last hours)

LINE = re.compile(r"[\[<](\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)[\]>]\s*(.*)")


def read_boots(path):
    """[(time, vin, scheduled?)] in time order; one entry per logged Vin reading, plus
    (time, None, "cutoff") for each low-voltage cutoff."""
    boots = []
    for line in open(path, encoding="utf-8", errors="replace"):
        m = LINE.match(line)
        if not m:
            continue
        msg = m.group(2)
        t = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S")
        v = re.search(r"Current Vin=([\d.]+)V", msg)
        if "too low" in msg:  # "...because input voltge is too low: Vin=3.26V, Vlow=3.3V"
            boots.append([t, None, "cutoff"])
        elif v:
            boots.append([t, float(v.group(1)), False])
        elif "System starts up because" in msg and boots and boots[-1][1] is not None:
            boots[-1][2] = "scheduled startup" in msg
    boots.sort(key=lambda b: b[0])
    return boots


def split_cycles(boots):
    cycles, cur, last_v = [], [], None
    for b in boots:
        if b[1] is None:  # cutoff marker stays in the current cycle
            cur.append(b)
            continue
        if b[1] > USB_V or (last_v is not None and b[1] - last_v > RECHARGE_JUMP):
            if cur:
                cycles.append(cur)
            cur = [] if b[1] > USB_V else [b]
            last_v = None if b[1] > USB_V else b[1]
            continue
        cur.append(b)
        last_v = b[1]
    if cur:
        cycles.append(cur)
    return cycles


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    use_median = "--median" in sys.argv
    path = args[0] if args else "/home/pi/wittypi/wittyPi.log"
    cycles = []
    for c in split_cycles(read_boots(path)):
        cut = next((i for i, b in enumerate(c) if b[1] is None), None)
        if cut is None:
            continue  # recharged before it ran out
        c = c[:cut]
        if (len(c) >= MIN_WAKES and c[0][1] >= FULL_V
                and sum(b[2] is True for b in c) >= MIN_SCHEDULED * len(c)):
            cycles.append(c)
    if not cycles:
        sys.exit("No discharge cycles that ran down to a low-voltage cutoff found.")

    print(f"Cycles used (full -> low-voltage cutoff): {len(cycles)}")
    for c in cycles:
        print(f"  {c[0][0]:%Y-%m-%d} -> {c[-1][0]:%Y-%m-%d}  {len(c):4d} wakes  "
              f"{c[0][1]:.2f} -> {c[-1][1]:.2f} V at the last boot before the cutoff")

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
        cautious = not use_median and v < CAUTIOUS_BELOW_V
        pct = max(last, round(q[0] if cautious else med))  # keep the curve rising
        curve.append((v, pct))
        last = pct
    curve[0] = (curve[0][0], 0)
    curve[-1] = (curve[-1][0], 100)

    print(f"\nHighest boot reading before a cutoff: {max(c[-1][1] for c in cycles):.2f} V")
    kind = "median" if use_median else f"25th percentile below {CAUTIOUS_BELOW_V} V, median above"
    print(f"\nEMPIRICAL_BATTERY_CURVE = [  # {kind}")
    for v, pct in curve:
        print(f"    ({v:.2f}, {pct}),")
    print("]")


if __name__ == "__main__":
    main()
