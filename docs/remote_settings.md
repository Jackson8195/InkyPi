# Changing settings while the Inky is mounted

While the Inky is in a mount, the web UI never starts: it wakes, draws its playlist and powers off.
To change settings anyway, edit `remote/pending_settings.json`, commit and push it to `my-edits`.
On the next wake (once Wi-Fi is up, before the playlist runs) the Pi fetches the file from GitHub.
If the file differs from the last one it applied, it merges the values into `device.json`.

**The repo is public: never put API keys or other secrets in this file.**

## Inky Remote (phone page)

https://jackson8195.github.io/InkyPi/inky-remote/ is a phone-friendly form that edits the queue for you.
It shows the Inky's settings from `remote/inky_snapshot.json`; tapping **Send** commits the queue file.
The first time on each phone it asks for a GitHub fine-grained token limited to this repo with
*Contents: Read and write*. The token is kept only in that browser.

The snapshot only holds a whitelist of values (`SNAPSHOT_*` in `src/utils/remote_settings.py`), so
private settings such as calendar URLs or locations never reach the public repo. Refresh it while the
Pi is awake:

```bash
ssh pi@192.168.18.24 "cd /home/pi/InkyPi && sudo python3 src/utils/remote_settings.py snapshot" > remote/inky_snapshot.json
git add remote/inky_snapshot.json && git commit -m "Inky snapshot" && git push
```

## File format

```json
{
  "note": "why I changed it (any text; edit this to re-apply the same values)",
  "device":    {"plugin_cycle_interval_seconds": 1800, "image_settings": {"contrast": 1.2}},
  "playlists": [{"name": "Bird Feeder", "wittypi_cycle_minutes": 30}],
  "plugins":   [{"playlist": "Bird Feeder", "instance": "Bird Cam",
                 "settings": {"ai_model": "gpt-image-2", "ai_prompt_suffix": null}}],
  "mounts":    {"010": "Bird Feeder"}
}
```

- Every section is optional. `device` dicts are merged key by key; `playlist_config` and `refresh_info` can't be set.
- `playlists` accepts `start_time`, `end_time` and the `wittypi_*` fields. If the mounted playlist's fields change, its Witty Pi schedule is rebuilt.
- `plugins` matches the playlist name and the instance name shown in the UI. `null` removes a setting.
- `mounts` maps a magnet pattern to a playlist, e.g. `{"010": "BirdCam", "101": null}`. The bits are A0A1A2 and `0` means a magnet is present (the same as the playlist page). `null` unassigns; `111` (no magnets) can't be assigned. A playlist can be on several mounts (e.g. `{"010": "Weather", "011": "Weather"}`); assigning one mount leaves the others alone. If the update reassigns the mount the Inky is sitting in, it runs the new playlist on that same wake (it reuses the magnet pattern it read at boot). If the mount is left with nothing, the Inky stays on with its web page.
- **Applied once per version of the file.** Unchanged file means nothing happens, even if you changed the same setting in the web UI since. To push the same values again, edit `note`.
- Changes made through it apply on the same wake. Results (what changed, what was skipped) are in `src/config/remote_settings_state.json` on the Pi and in the service log (`Remote settings:` lines).
- No network, a missing file or bad JSON: nothing is changed and the wake carries on normally.
- Override the URL with `remote_settings_url` in `device.json`.
