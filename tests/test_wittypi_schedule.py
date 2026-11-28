"""remove_schedule must clear the alarm stored in the Witty Pi, not just delete schedule.wpi."""
import subprocess
from unittest import mock

from src.utils import wittypi_schedule
from src.utils.wittypi_schedule import WittyPiScheduleGenerator, clear_wittypi_alarms


def _ok(*args, **kwargs):
    return subprocess.CompletedProcess(args, 0, "", "")


def test_remove_schedule_deletes_file_and_clears_alarms(tmp_path):
    schedule = tmp_path / "schedule.wpi"
    schedule.write_text("BEGIN ...")
    utilities = tmp_path / "utilities.sh"
    utilities.write_text("")

    with mock.patch.object(wittypi_schedule.subprocess, "run", side_effect=_ok) as run:
        assert WittyPiScheduleGenerator.remove_schedule(str(schedule), str(utilities))

    assert not schedule.exists()
    run.assert_called_once()
    script = run.call_args.args[0][-1]
    assert str(utilities) in script
    assert "clear_startup_time" in script and "clear_shutdown_time" in script


def test_remove_schedule_clears_alarms_even_without_schedule_file(tmp_path):
    # A stale alarm can outlive the file (e.g. the file was removed on an earlier boot).
    utilities = tmp_path / "utilities.sh"
    utilities.write_text("")
    with mock.patch.object(wittypi_schedule.subprocess, "run", side_effect=_ok) as run:
        assert WittyPiScheduleGenerator.remove_schedule(str(tmp_path / "none.wpi"), str(utilities))
    run.assert_called_once()


def test_clear_alarms_skipped_without_wittypi_software(tmp_path):
    with mock.patch.object(wittypi_schedule.subprocess, "run") as run:
        assert clear_wittypi_alarms(str(tmp_path / "missing.sh"))
    run.assert_not_called()


def test_clear_alarms_reports_failure(tmp_path):
    utilities = tmp_path / "utilities.sh"
    utilities.write_text("")
    failed = subprocess.CompletedProcess([], 1, "", "i2c error")
    with mock.patch.object(wittypi_schedule.subprocess, "run", return_value=failed):
        assert not clear_wittypi_alarms(str(utilities))
