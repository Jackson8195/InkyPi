"""read_witty_status (next startup + smoothed Vin) and the battery curve."""
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from utils.uptime_tracker import read_witty_status, vin_to_percent  # noqa: E402

LOG = """\
[2026-11-27 10:00:01] Current Vin=3.69V, Vout=5.2V, Iout=0.17A
[2026-11-27 10:00:01] System starts up because scheduled startup is due.
[2026-11-27 10:00:40] Schedule next startup at: 2026-11-27 13:00:00
[2026-11-27 13:00:01] Current Vin=3.63V, Vout=5.2V, Iout=0.17A
[2026-11-27 13:00:40] Schedule next startup at: 2026-11-27 16:00:00
[2026-11-27 16:00:01] Current Vin=3.69V, Vout=5.2V, Iout=0.17A
[2026-11-27 16:00:40] Schedule next startup at: 2026-11-27 19:00:00
[2026-11-27 19:00:01] Current Vin=3.63V, Vout=5.2V, Iout=0.17A
"""


def _files(tmp_path, log, schedule):
    log_path = tmp_path / "wittyPi.log"
    log_path.write_text(log)
    sched = tmp_path / "schedule.wpi"
    if schedule:
        sched.write_text("BEGIN ...")
    return log_path, sched


def test_next_startup_only_while_a_schedule_exists(tmp_path):
    (tmp_path / "a").mkdir(); (tmp_path / "b").mkdir()
    log, sched = _files(tmp_path / "a", LOG, schedule=True)
    assert read_witty_status(log, sched)["next_startup"] == datetime(2026, 11, 27, 19, 0)
    log, sched = _files(tmp_path / "b", LOG, schedule=False)
    assert read_witty_status(log, sched)["next_startup"] is None  # stale log line ignored


def test_vin_is_average_of_last_three_readings(tmp_path):
    log, sched = _files(tmp_path, LOG, schedule=False)
    assert read_witty_status(log, sched)["vin"] == round((3.63 + 3.69 + 3.63) / 3, 2)


def test_readings_from_before_a_recharge_are_ignored(tmp_path):
    log, sched = _files(tmp_path, LOG + "[2026-11-28 09:00:01] Current Vin=4.18V, Vout=5.2V, Iout=0.17A\n",
                        schedule=False)
    assert read_witty_status(log, sched)["vin"] == 4.18


def test_on_charger_reports_the_usb_voltage(tmp_path):
    log, sched = _files(tmp_path, LOG + "[2026-11-28 09:00:01] Current Vin=5.1V, Vout=5.2V, Iout=0.17A\n",
                        schedule=False)
    assert read_witty_status(log, sched)["vin"] == 5.1
    assert vin_to_percent(5.1) == 100


def test_missing_log(tmp_path):
    assert read_witty_status(tmp_path / "none.log", tmp_path / "none.wpi") == {"vin": None, "next_startup": None}


def test_curve_end_points_and_tail():
    assert vin_to_percent(3.1) == 0
    assert vin_to_percent(4.2) == 100
    assert vin_to_percent(3.38) == 0
    assert vin_to_percent(3.57) <= 20  # has died at this boot reading in cold weather: show red
    assert 39 <= vin_to_percent(3.66) <= 41  # between 3.63 (32) and 3.69 (48)
