# Changing settings while the Inky is mounted

While the Inky is in a mount, the web UI never starts: it wakes, draws what that mount shows and powers off.
To change settings anyway, edit `remote/pending_settings.json`, commit and push it to `my-edits`.
On the next wake (once Wi-Fi is up, before drawing) the Pi fetches the file from GitHub.
If the file differs from the last one it applied, it merges the values into `device.json`.

**The repo is public: never put API keys or other secrets in this file.**

## Inky Remote (phone page)

https://jackson8195.github.io/InkyPi/inky-remote/ is a phone-friendly form that edits the queue for you.
It shows the Inky's settings from `remote/inky_snapshot.json`; tapping **Send** commits the queue file.
There's a tab for each Library item (mounted items first), a **Mounts** tab (what each mount shows, its
wake schedule, adding and removing mounts) and **Display**. A queue written before the Library (naming
playlists) is dropped on the next send, since the Inky already applied it.
The first time on each phone it asks for a GitHub fine-grained token limited to this repo with
*Contents: Read and write*. The token is kept only in that browser.

The snapshot only holds a whitelist of values (`SNAPSHOT_*` in `src/utils/remote_settings.py`), so
private settings such as calendar URLs or locations never reach the public repo. Refresh it while the
Pi is awake:

```bash
ssh pi@192.168.18.24 "cd /home/pi/InkyPi && sudo python3 src/utils/remote_settings.py snapshot" > remote/inky_snapshot.json
git add remote/inky_snapshot.json && git commit -m "Inky snapshot" && git push
```

## Battery mode: the Library and mounts

In a mount the Inky doesn't use playlists. `device.json` holds:

- `library`: saved plugin settings, each `{"name", "plugin_id", "settings"}`. Settings stay there
  whether or not a mount shows them, so switching a mount away and back loses nothing.
- `mounts`: keyed by magnet pattern (A0A1A2, `0` = magnet present; `111` means out of a mount),
  each `{"name", "shows": <Library item name>, "wake": {"enabled", "start", "end", "cycle_minutes", "timezone"}}`.
  Several mounts can show the same item. `wake` is what the Witty Pi schedule is generated from.

On the Pi's web page (out of a mount), the mount icon on the home page opens **Mounts & Library**:
add or edit mounts (name, magnets, what it shows, wake schedule) and see which mounts use each
Library item. To add to the Library, open a plugin and tap **Save to Library**; the pencil on a Library
item reopens it with its settings filled in. Wake changes take effect the next time the Inky starts
in that mount, since that's when the Witty Pi schedule is written.

The first boot of this code moves the old mount → playlist assignments over (copying each playlist's
plugin into the Library and its Witty Pi times to the mount) and backs up `device.json` to
`device.json.bak-before-library`. Playlists are left alone and keep working unmounted, as in upstream
InkyPi; they no longer program the Witty Pi.

## File format

```json
{
  "note": "why I changed it (any text; edit this to re-apply the same values)",
  "device":  {"plugin_cycle_interval_seconds": 1800, "image_settings": {"contrast": 1.2}},
  "library": [{"name": "Weather", "settings": {"sceneTheme": "chesapeake", "customTitle": null}}],
  "mounts":  {"011": {"name": "Office", "shows": "Weather", "wake": {"cycle_minutes": 30}},
              "101": null}
}
```

- Every section is optional. `device` dicts are merged key by key; `playlist_config`, `refresh_info`,
  `library` and `mounts` can't be set through `device`.
- `library` matches items by name and merges their settings; `null` removes a setting. An entry
  with a `plugin_id` that isn't in the Library yet is added.
- `mounts`: `null` removes a mount. Otherwise `name` and `shows` replace, and `wake` is merged key by
  key. A new mount needs `shows` and starts with waking off. The old form naming a playlist
  (`{"011": "Weather"}`) still works: it copies that playlist's plugin into the Library and shows it.
- If the update changes the mount the Inky is sitting in, it takes effect on that same wake: a new
  `shows` is drawn, and changed `wake` times rebuild the Witty Pi schedule. If the mount is removed,
  the Inky stays on with its web page.
- `playlists` (`start_time`, `end_time`) and `plugins` (`{"playlist", "instance", "settings"}`) edit
  the upstream playlists used when unmounted.
- **Applied once per version of the file.** Unchanged file means nothing happens, even if you changed the same setting in the web UI since. To push the same values again, edit `note`.
- Changes made through it apply on the same wake. Results (what changed, what was skipped) are in `src/config/remote_settings_state.json` on the Pi and in the service log (`Remote settings:` lines).
- No network, a missing file or bad JSON: nothing is changed and the wake carries on normally.
- Override the URL with `remote_settings_url` in `device.json`.
