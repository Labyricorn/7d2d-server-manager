# 7D2D Server Manager

Web-based management UI for 7 Days to Die dedicated servers. Manage server start/stop, saves, mods, settings, players, backups, and updates from a browser.

## Requirements

- Ubuntu 22.04+ or Debian 12+ (x86_64)
- Root access
- ~20 GB free disk space (14 GB for game files)

## Deploy on a fresh server

```bash
git clone https://github.com/Labyricorn/7d2d-server-manager /root/7d2d
cd /root/7d2d
chmod +x install.sh
sudo ./install.sh
```

Open the manager at **http://\<server-ip\>:5000**

## Install the game server

The game server files (~14 GB) are downloaded separately via SteamCMD:

```bash
sudo ./install.sh --install-game
```

Re-running `install.sh` is safe — it skips steps that are already done.

## Ports

| Port  | Protocol | Purpose              |
|-------|----------|----------------------|
| 5000  | TCP      | Manager web UI       |
| 26900 | TCP/UDP  | Game server          |
| 8081  | TCP      | Telnet (local only)  |

## Features

- **Dashboard** — server start/stop/restart, uptime, player count
- **Server Settings** — edit serverconfig.xml with live validation warnings
- **Saves & Backups** — browse saves, create/restore/import/export backups
- **Players** — view player data, export/import/delete player characters
- **Mods** — upload mods to a store, install/uninstall with restart guidance
- **Logs** — live server journal log + manager activity log
- **Updates** — switch Steam branches, update game files via SteamCMD
- **World Gen** — configure random world generation and manage generated worlds
- **Troubleshoot** — system diagnostics, SteamCMD/game install, disk usage and log cleanup

## Dependencies

- Python 3 (stdlib only, no venv needed)
- Flask (`python3-flask` via apt)
- SteamCMD (`steamcmd` via apt, for game install/update)
