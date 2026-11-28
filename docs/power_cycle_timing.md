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

Runs A–C were full wake cycles at boot (fetch → render → panel refresh) with the Pi out of the mount,
using a temporary fixed `startup_playlist` with `shutdown_after_refresh: false`, logged by
`cycle_timing.csv`. Seconds since kernel start (firmware/bootloader time before that is not included
and didn't change).

| Milestone | Baseline (est.) | A: services off + rsvg | B: + lazy plugins | C: + no network wait, no CPU quota |
|---|---|---|---|---|
| InkyPi service starts | ~31 | 29.1 | 25.6 | **11.3** |
| Ready to run playlist | ~72 | 47.5 | 35.4 | **19.3** (network ready 26.4) |
| Render | 32.8 | 3.9 | ~3.7 | **2.9** |
| E-ink refresh | ~28 | 27.2 | ~27 | 27.0 |
| **Playlist done** | **~134** | **82.3** | **68.1** | **58.9** |
| + shutdown (est.) | ~10 | | | ~10 |
| **Total awake** | **≈ 145** | | | **≈ 69** |

Run A also rebuilt the Witty Pi schedule (~2.5 s) and B/C did not, so ~2.5 s of A→B is not from lazy loading.

| Date | Change | Commit | Effect |
|---|---|---|---|
| 2026-11-28 | Baseline | — | ≈ 145 s awake per wake |
| 2026-11-28 | Disable desktop (boot to multi-user), cloud-init, ModemManager, udisks2, bluetooth, apt/man-db/dpkg/e2scrub timers | Pi only — undo steps in `/home/pi/boot-tuning-20261128.txt` | InkyPi ready ~27 s sooner |
| 2026-11-28 | Weather Scenes renders with `rsvg-convert` instead of headless Chromium | 396b465 | render 32.8 s → ~3 s |
| 2026-11-28 | Lazy plugin loading | 146bb30 | "Starting InkyPi" → refresh task 9.8 s → 0.3 s |
| 2026-11-28 | Service starts without waiting for network; CPUQuota=40% removed | bfec038 | service starts at 11 s instead of 26 s |
| 2026-11-28 | First real mounted wake (Weather) | — | playlist done 58.7 s, shutdown command 58.7 s; network ready 26.6 s (InkyPi waited ~7.5 s for it) |
| 2026-11-28 | Wi-Fi moved from netplan to a native NetworkManager profile | Pi only — undo steps in `/home/pi/boot-tuning-20261128.txt` | Wi-Fi up at 19.8 s instead of 26.1 s; the network wait is ~0 |
| | **Total** | | **playlist done ~134 s → 58.9 s; awake ≈ 145 s → ≈ 69 s (−52%)** |

### What's left

- **E-ink refresh, 27 s** — now ~40% of the cycle; fixed by the Spectra 6 panel.
- **Wi-Fi** — fixed: it was ~26 s because NetworkManager re-ran `netplan generate` + a systemd
  daemon-reload three times per boot (~2 s each, slowing everything else too). Association + DHCP
  itself takes only ~1.5 s, so a static IP isn't worth it. One reload remains (NetworkManager's
  netplan check at start-up, 15.7–17.9 s); removing it might save 1–2 s of InkyPi start-up.
- **Shutdown** — not measured yet; the next mounted wake will log `shutdown_cmd`.
