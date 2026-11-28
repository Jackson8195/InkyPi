---
name: inky-ssh
description: SSH access to the InkyPi Raspberry Pi (pi@192.168.18.24, hostname inky-pizero2w.local). Use for any Pi access — reading files, checking logs, inspecting services, running diagnostics, or deploying code to the Pi.
---

# InkyPi SSH

General-purpose SSH access to the InkyPi at `pi@192.168.18.24` (hostname `inky-pizero2w.local`). Use this skill for any Pi access: reading files, checking logs, inspecting services, running diagnostics, or deploying code.

## Safety rule
**NEVER run write, delete, or destructive commands** (file writes, rm, mv, systemctl stop/restart, git restore, pip install, etc.) **without first describing the command to the user and getting explicit approval.** Read-only commands (ls, cat, journalctl, systemctl status, git log, ps, df, etc.) may run freely.

## SSH connection
Always use IP directly with keepalive options to prevent hangs that block remote control sessions.

**Key selection (works on any machine):** some machines have a dedicated `~/.ssh/pi_inky` key; others authenticate with the default key (`~/.ssh/id_ed25519` / `id_rsa`). Use `pi_inky` when it exists, otherwise fall back to the default key. Run every SSH call through this snippet (shell state doesn't persist between Bash calls, so include it each time):
```bash
K=$([ -f ~/.ssh/pi_inky ] && echo "-o IdentitiesOnly=yes -i $HOME/.ssh/pi_inky"); ssh -o ConnectTimeout=30 -o ServerAliveInterval=10 -o ServerAliveCountMax=3 -o BatchMode=yes $K pi@192.168.18.24 "<command>"
```
`BatchMode=yes` makes auth failures error out immediately instead of hanging on a password prompt. If it fails with `Permission denied (publickey)`, tell the user which key was tried and that this machine needs a key authorized on the Pi (`ssh-copy-id pi@192.168.18.24`) — don't guess other keys or passwords.

**Never omit `ServerAliveInterval` and `ServerAliveCountMax`** — `ConnectTimeout` only covers the initial handshake; without keepalives, commands like `git pull` can hang indefinitely.

If the IP has changed (e.g. new router), rediscover it via mDNS: `getent hosts inky-pizero2w.local` on Linux/macOS, or `ping -4 -n 1 inky-pizero2w.local` on Windows (no `getent` in Git Bash) (hostname stays `Inky-PiZero2W`).

## Deploy to Pi
When asked to deploy the current branch:
1. Confirm with the user before running (this is a write operation).
2. **Check for pending local changes** (`git status`). If there are uncommitted changes, commit them first. If the branch is ahead of remote, push it.
3. Run restore and pull (using the SSH snippet above): `"cd /home/pi/InkyPi && git restore . && git pull 2>&1"`. `src/config/uptime.json` (battery counters) is untracked and survives this; if a pull would ever delete a file holding device state, back it up first and restore it after.
4. Restart the service (using the SSH snippet above): `"sudo systemctl restart inkypi.service && echo restarted"`
5. Report what files changed and confirm the service restarted.

## Battery reset
Script: `/home/pi/Documents/set_full_charge.py`
**Only run this when the user explicitly asks.** Command: `python3 /home/pi/Documents/set_full_charge.py`
The same reset is also available as the **Mark Fully Charged** button on the web UI Settings page (`POST /battery_full_charge`).

## Common tasks
- **Check service logs:** `journalctl -u inkypi.service -n 50 --no-pager`
- **Service status:** `systemctl status inkypi.service`
- **Disk usage:** `df -h`
- **Running processes:** `ps aux | grep python`
- **InkyPi directory:** `/home/pi/InkyPi`
