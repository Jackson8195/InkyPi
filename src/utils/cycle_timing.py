"""Record how long each mounted wake cycle takes, in seconds since power-on.

Times come from /proc (the kernel's monotonic uptime), not the wall clock, so
the Witty Pi / network clock corrections made during boot can't distort them.
One CSV row per startup-playlist run is appended to src/config/cycle_timing.csv,
which survives power-offs (the Pi's journal does not).
"""
import csv
import logging
import os
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)

TIMING_FILE = Path(__file__).resolve().parent.parent / "config" / "cycle_timing.csv"
FIELDS = ["wall_time", "playlist", "service_start", "startup_begin", "mount_detected",
          "playlist_done", "shutdown_cmd", "network_ready"]


def seconds_since_boot():
    try:
        with open("/proc/uptime") as f:
            return round(float(f.read().split()[0]), 1)
    except OSError:
        return None


def process_start_since_boot():
    """When this Python process started, in seconds since boot (field 22 of /proc/self/stat)."""
    try:
        with open("/proc/self/stat") as f:
            after_name = f.read().rsplit(")", 1)[1].split()  # fields from #3 (state) onward
        return round(int(after_name[19]) / os.sysconf("SC_CLK_TCK"), 1)
    except Exception:
        return None


class CycleTimer:
    def __init__(self):
        self.playlist = None
        self.marks = {"service_start": process_start_since_boot()}
        self.saved = False

    def mark(self, name):
        self.marks[name] = seconds_since_boot()

    def save(self):
        if self.saved:
            return
        self.saved = True
        logger.info("Cycle timing (s since power-on): " +
                    ", ".join(f"{k}={v}" for k, v in self.marks.items()))
        try:
            is_new = not TIMING_FILE.exists()
            if not is_new:
                with open(TIMING_FILE, newline="") as f:
                    rows = list(csv.DictReader(f))
                    old_fields = rows[0].keys() if rows else []
                if list(old_fields) and list(old_fields) != FIELDS:
                    # A column was added since the file was started: rewrite with the new header.
                    with open(TIMING_FILE, "w", newline="") as f:
                        writer = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
                        writer.writeheader()
                        writer.writerows(rows)
            with open(TIMING_FILE, "a", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
                if is_new:
                    writer.writeheader()
                writer.writerow({"wall_time": datetime.now().isoformat(timespec="seconds"),
                                 "playlist": self.playlist or "", **self.marks})
        except Exception as e:
            logger.warning(f"Could not write cycle timing: {e}")
