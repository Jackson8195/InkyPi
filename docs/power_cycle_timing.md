# Power cycle timing

Goal: shorten each Witty Pi wake cycle (power-on → weather on the panel → power-off) to save battery.
Every second the Pi Zero 2 W is awake costs battery, so this file tracks where the time goes and how it changes.

## How it's measured

- **Every mounted wake** appends one row to `src/config/cycle_timing.csv` on the Pi (not in git).
  Columns are **seconds since power-on** (kernel uptime, so boot-time clock corrections can't distort them):
  `service_start` (InkyPi process starts), `startup_begin`, `mount_detected`, `playlist_done`
  (fetch + render + panel refresh finished), `shutdown_cmd`. Code: `src/utils/cycle_timing.py`.
- The same numbers are logged as a `Cycle timing (s since power-on)` line in the InkyPi journal.
- The Pi's journal is not persistent, so per-step detail (render vs. panel) comes from the live journal
  during a session: `Manual update requested` → `Using timezone…` (fetch done) → `Updating display`
  (render done) → `Displaying image to Inky display` → request returns (panel done).

Read the CSV:

```bash
ssh pi@<pi> "column -s, -t /home/pi/InkyPi/src/config/cycle_timing.csv"
```

## Baseline — 2026-11-28 (before any optimization)

Measured on the Pi out of the mount (boot timings from `systemd-analyze`, step timings from the journal),
Weather Scenes plugin, OpenWeatherMap.

| Stage | Time | Notes |
|---|---|---|
| Firmware + kernel + userspace until network is up | ~31 s (+ firmware) | kernel 4.5 s, userspace 26.3 s to `network-online.target`. Biggest units: NetworkManager 11.8 s, apt-daily-upgrade 9.1 s, cloud-init ~7.5 s, udisks2 2.1 s, e2scrub_reap 2.1 s, dpkg-db-backup 2.0 s, ModemManager 1.7 s |
| InkyPi service start → mount check | ~41 s | +15 s to "Starting InkyPi", +25 s more to "Starting refresh task" (warm restart: ~24 s) |
| Weather fetch (OpenWeatherMap) | 0.6 s | |
| Render (headless Chromium screenshot) | 32.8 s | largest single step |
| Save image | 1.0 s | |
| E-ink refresh (`set_image` + `show`) | ~28 s | |
| Shutdown → Witty Pi cuts power | ~10 s (estimate) | not logged yet |
| **Total awake per wake** | **≈ 145–150 s** | |

Witty Pi log cross-check: alarm at hh:00:00, daemon logs "Schedule next startup" at hh:00:30.

### Detail (warm measurements, Pi Zero 2 W, 416 MB RAM, `ondemand` governor)

- **Chromium alone:** screenshotting a trivial "hi" page with the same flags takes **~21 s**, so ~21 of the
  32.8 s render is Chromium start-up; the Weather Scenes page adds ~12 s.
- **InkyPi imports:** ~6.8 s warm. Largest: `refresh_task` tree 2.4 s, `inky` 1.8 s (numpy 1.0 s),
  `requests` 1.2 s, `flask` 0.9 s, plugin registry 0.7 s.
- **`load_plugins`:** 5.7 s warm — imports every plugin, though a wake only needs Weather Scenes.
- At boot these run cold and alongside other services, hence 15 s + 25 s instead of ~7 s + ~6 s.
- InkyPi waits for `network-online.target` (~26 s after kernel) before starting at all.

## Progress log

| Date | Change | Total awake | Notes |
|---|---|---|---|
| 2026-11-28 | Baseline | ≈ 145–150 s | see table above |
