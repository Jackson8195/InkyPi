# src/utils/uptime_tracker.py
import json
import os
from datetime import datetime, timezone
import re
from pathlib import Path
import time
from typing import Optional

import psutil

STATE_FILE = os.path.join(
    os.path.dirname(__file__),  # /src/utils
    "..",                        # /src
    "config",
    "uptime.json"
)

def _now_utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _get_boot_time_epoch() -> int:
    """Return the system boot time as an epoch (seconds)."""
    try:
        return int(psutil.boot_time())
    except Exception:
        # Fallback best-effort using proc if psutil fails
        try:
            with open("/proc/stat", "r") as f:
                # Not reliable for boot time; last resort return current time
                return int(time.time())
        except Exception:
            return int(time.time())


def _get_system_uptime_seconds() -> int:
    """Return system uptime in whole seconds since last boot."""
    bt = _get_boot_time_epoch()
    now = time.time()
    uptime = int(now - bt)
    return max(0, uptime)


def load_state():
    state_file = Path(STATE_FILE)
    
    # If file doesn't exist, create with defaults
    if not state_file.exists():
        now_iso = _now_utc_iso()
        default_state = {
            "battery_full_charge_time": now_iso,
            "total_runtime_seconds": 0,
            # Track last seen boot and uptime to avoid counting offline time
            "last_boot_time": _get_boot_time_epoch(),
            "last_uptime": _get_system_uptime_seconds(),
            "last_update": now_iso,
        }
        with open(state_file, 'w') as f:
            json.dump(default_state, f)
        return default_state
    
    # File exists — load it without overwriting
    with open(state_file, 'r') as f:
        return json.load(f)

def save_state(state):
    """Save uptime state to JSON file."""
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2)

def seconds_to_dhms(sec):
    """Convert seconds to D:H:M:S string."""
    d = sec // 86400
    h = (sec % 86400) // 3600
    m = (sec % 3600) // 60
    s = sec % 60
    return f"{d}d {h}h {m}m {s}s"

def append_runtime():
    """
    Update cumulative runtime since last full charge using OS uptime.

    We compute deltas based on system uptime so any power-off period
    is not counted. Across reboots, we only add the current session's
    uptime since boot at the first call after boot.
    """
    state = load_state()

    current_boot_time = _get_boot_time_epoch()
    current_uptime = _get_system_uptime_seconds()

    # Migrate/initialize state fields if missing
    last_boot_time = state.get("last_boot_time")
    last_uptime = state.get("last_uptime")

    delta = 0
    if isinstance(last_boot_time, int) and isinstance(last_uptime, int):
        if current_boot_time == last_boot_time:
            # Same boot session: add elapsed uptime since last update
            delta = max(0, current_uptime - last_uptime)
        else:
            # Boot changed: add uptime since new boot start (first-call-after-boot)
            delta = max(0, current_uptime)
    else:
        # No prior baseline: don't assume anything, just anchor now
        delta = 0

    state["total_runtime_seconds"] = int(state.get("total_runtime_seconds", 0)) + int(delta)
    state["last_update"] = _now_utc_iso()
    state["last_boot_time"] = current_boot_time
    state["last_uptime"] = current_uptime

    save_state(state)

    return state["total_runtime_seconds"]

def get_total_runtime():
    """Return D:H:M:S string for total runtime since last full charge."""
    state = load_state()
    return seconds_to_dhms(state.get("total_runtime_seconds", 0))

def _parse_iso_or_epoch(value: Optional[object]) -> Optional[datetime]:
    if value is None:
        return None
    # Accept ISO 8601 strings
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value)
        except Exception:
            return None
    # Accept numeric epoch seconds from older state
    try:
        return datetime.fromtimestamp(float(value), tz=timezone.utc)
    except Exception:
        return None


def get_battery_uptime():
    """Return D:H:M:S string since last full charge, or None if not set."""
    state = load_state()
    fc_time = state.get("battery_full_charge_time")
    fc = _parse_iso_or_epoch(fc_time)
    if not fc:
        return None
    now = datetime.now(timezone.utc)
    return seconds_to_dhms(int((now - fc).total_seconds()))

def set_full_charge_now():
    """Reset full charge timestamp to current time and zero runtime.

    Also anchors the uptime baseline to avoid re-counting current session.
    """
    state = load_state()
    now_iso = _now_utc_iso()
    state["battery_full_charge_time"] = now_iso
    state["total_runtime_seconds"] = 0
    state["last_update"] = now_iso
    state["last_boot_time"] = _get_boot_time_epoch()
    state["last_uptime"] = _get_system_uptime_seconds()
    save_state(state)
    return state["battery_full_charge_time"]

WITTY_LOG = Path("/home/pi/wittypi/wittyPi.log")
WITTY_SCHEDULE = Path("/home/pi/wittypi/schedule.wpi")

# Vin (as the Witty Pi reports it at boot) -> % charge left, fitted by
# scripts/fit_battery_curve.py from the 4 discharge cycles in wittyPi.log (2026) that started
# full and ran on scheduled wakes until the Witty Pi's low-voltage cutoff (3.3 V) shut the Pi
# off; % = share of that cycle's wakes still to come. Cycles recharged before the cutoff
# are left out (their real remaining charge is unknown).
# Conservative near empty: below 3.70 V it uses the worse quarter of cycles, because the boot
# reading sits on a low plateau and gives little warning (in cold weather the Pi has died with
# its last boot reading 3.57 V, which is 18% here and already red on the battery bars).
EMPIRICAL_BATTERY_CURVE = [
    (3.38, 0),
    (3.44, 5),
    (3.50, 11),
    (3.57, 18),
    (3.63, 32),
    (3.69, 48),
    (3.75, 60),
    (3.81, 65),
    (3.87, 70),
    (3.93, 78),
    (4.00, 84),
    (4.06, 92),
    (4.12, 97),
    (4.18, 100),
]

VIN_SMOOTHING_READINGS = 3   # average this many recent battery readings
VIN_USB_THRESHOLD = 4.4      # above this the Witty Pi is on USB/charger power, not the battery
VIN_RECHARGE_JUMP = 0.15     # a rise this big between readings means the battery was recharged

_VIN_RE = re.compile(r"Current\s+Vin\s*=\s*([\d.]+)", re.IGNORECASE)
_NEXT_RE = re.compile(r"Schedule\s+next\s+startup\s+at:\s*(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})",
                      re.IGNORECASE)


def read_witty_status(log_path=None, schedule_path=None):
    """Read Witty Pi status from its log file.

    Returns:
        dict: {'vin': float or None, 'next_startup': datetime or None}

    'vin' is the average of the last few battery readings since the last recharge (one is
    logged per boot; single readings flicker between ~0.06 V steps). USB-powered readings are
    ignored. 'next_startup' is only given while a schedule exists: the log keeps old
    "Schedule next startup" lines after a schedule is removed, which showed stale times.
    """
    log_path = Path(log_path or WITTY_LOG)
    schedule_path = Path(schedule_path or WITTY_SCHEDULE)
    result = {'vin': None, 'next_startup': None}

    try:
        lines = log_path.read_text(errors="replace").strip().splitlines()
    except Exception:
        return result

    want_next = schedule_path.exists()
    readings = []          # newest first
    vin_done = False
    for line in reversed(lines):
        if not vin_done:
            m = _VIN_RE.search(line)
            if m:
                v = float(m.group(1))
                if not readings and v > VIN_USB_THRESHOLD:
                    result['vin'] = v          # on the charger right now: report it as-is
                    vin_done = True
                elif v > VIN_USB_THRESHOLD or (readings and readings[-1] - v > VIN_RECHARGE_JUMP):
                    vin_done = True            # charger / recharge before this: older readings don't count
                else:
                    readings.append(v)
                    vin_done = len(readings) >= VIN_SMOOTHING_READINGS
        if want_next and result['next_startup'] is None:
            m = _NEXT_RE.search(line)
            if m:
                result['next_startup'] = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S")
        if vin_done and (result['next_startup'] or not want_next):
            break

    if result['vin'] is None and readings:
        result['vin'] = round(sum(readings) / len(readings), 2)
    return result

def vin_to_percent(v, v_empty=3.3, v_full=4.2):
    if v is None:
        return None

    # Preserve the legacy linear behavior if callers explicitly provide a
    # custom range. The default path uses the observed device discharge curve.
    if (v_empty, v_full) != (3.3, 4.2):
        pct = (v - v_empty) / (v_full - v_empty) * 100
        return max(0, min(100, round(pct)))

    if v <= EMPIRICAL_BATTERY_CURVE[0][0]:
        return EMPIRICAL_BATTERY_CURVE[0][1]
    if v >= EMPIRICAL_BATTERY_CURVE[-1][0]:
        return EMPIRICAL_BATTERY_CURVE[-1][1]

    for (lower_v, lower_pct), (upper_v, upper_pct) in zip(
        EMPIRICAL_BATTERY_CURVE,
        EMPIRICAL_BATTERY_CURVE[1:],
    ):
        if lower_v <= v <= upper_v:
            span = upper_v - lower_v
            if span == 0:
                return round(upper_pct)
            ratio = (v - lower_v) / span
            pct = lower_pct + (upper_pct - lower_pct) * ratio
            return max(0, min(100, round(pct)))

    return None
