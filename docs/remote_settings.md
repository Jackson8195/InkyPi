# Changing settings while the Inky is mounted

While the Inky is in a mount, the web UI never starts: it wakes, draws its playlist and powers off.
To change settings anyway, edit `remote/pending_settings.json`, commit and push it to `my-edits`.
On the next wake (once Wi-Fi is up, before the playlist runs) the Pi fetches the file from GitHub.
If the file differs from the last one it applied, it merges the values into `device.json`.

**The repo is public: never put API keys or other secrets in this file.**

```json
{
  "note": "why I changed it (any text; edit this to re-apply the same values)",
  "device":    {"plugin_cycle_interval_seconds": 1800, "image_settings": {"contrast": 1.2}},
  "playlists": [{"name": "Bird Feeder", "wittypi_cycle_minutes": 30}],
  "plugins":   [{"playlist": "Bird Feeder", "instance": "Bird Cam",
                 "settings": {"ai_model": "gpt-image-2", "ai_prompt_suffix": null}}]
}
```

- Every section is optional. `device` dicts are merged key by key; `playlist_config` and `refresh_info` can't be set.
- `playlists` accepts `start_time`, `end_time` and the `wittypi_*` fields. If the mounted playlist's fields change, its Witty Pi schedule is rebuilt.
- `plugins` matches the playlist name and the instance name shown in the UI. `null` removes a setting.
- **Applied once per version of the file.** Unchanged file means nothing happens, even if you changed the same setting in the web UI since. To push the same values again, edit `note`.
- Changes made through it apply on the same wake. Results (what changed, what was skipped) are in `src/config/remote_settings_state.json` on the Pi and in the service log (`Remote settings:` lines).
- No network, a missing file or bad JSON: nothing is changed and the wake carries on normally.
- Override the URL with `remote_settings_url` in `device.json`.
