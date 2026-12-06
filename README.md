<div align="center">

# tream

**A cli to browse and watch movies, series, and anime from your terminal.**

Searches torrent indexers concurrently, streams directly into **MPV** or **VLC** via **TorrServer** in RAM with zero browser or disk clutter, and handles resumable downloads.

[![Status: Beta](https://img.shields.io/badge/status-beta-blue.svg)](#)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-green.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-yellow.svg)](LICENSE)

[Usage](#usage) · [Install](#install) · [Dependencies](#dependencies) · [Configuration](#configuration) · [Troubleshooting](#troubleshooting)

</div>

---

## Features

- **Fast terminal menus** — zero TUI bloat; navigate with arrows/`j`/`k`, live filter with `/`, and quick-pick with `1`–`9`
- **Multi-source concurrent search** — queries YTS, Apibay, Nyaa, Knaben, 1337x, and Torznab (Jackett / Prowlarr) with mirror fallbacks
- **Series & anime mode (`-s` / `--anime`)** — season/episode grouping, full-season MPV playlists (`n`/`p` navigation), auto-advance, and resume tracking
- **Subtitles out of the box** — auto-loads `.srt`/`.ass`/`.ssa`/`.vtt` bundled in torrents or fetches from OpenSubtitles REST without an API key
- **Live playback controls** — control MPV straight from the terminal (`n`, `p`, `Space`, arrows, `q`) over IPC
- **Resumable downloads (`-d`)** — multi-file selection with `.part` resume via HTTP `Range`
- **One-command TorrServer setup (`--setup`)** and built-in diagnostics (`--doctor`)

---

## Usage

```sh
tream "blade runner"                   # interactive search and stream
tream                                  # prompt for a search query
tream -s "breaking bad"                # series mode (episode picker + playlist)
tream --anime "frieren" --sub -q 1080p # anime shortcut (-s + nyaa + filters)
tream -c                               # continue the most recently watched item
tream -H                               # open watch history (-H --clear to wipe)
tream -d "ubuntu 24.04" ./isos         # download to a folder (resumable .part)
tream --magnet "magnet:?xt=urn:btih:…" # stream a magnet URI or infohash directly
tream --setup                          # download TorrServer for your OS/arch
tream -U                               # self-update tream
```

### Non-interactive / Scripting

```sh
tream --list "dune" -P yts --min-seeders 10
tream --pick 1 -q 1080p "big buck bunny"
tream -s --season 2 --episode 3 "severance"
tream -d --pick 1 "ubuntu" -o ~/Downloads -a
tream --json "blade runner" | jq '.[0].magnet'
```

### Keybinds

**In menus:**

| Key | Action |
| --- | --- |
| `↑` / `↓` or `j` / `k` | Move selection |
| `/` | Live type-to-filter (`Backspace` edit, `Esc` clear) |
| `1`–`9` | Quick-pick item #1–9 on screen |
| `PgUp` / `PgDn` | Jump 10 items |
| `Space` / `a` | Toggle / select all (file download list) |
| `Enter` | Confirm |
| `q` / `Esc` | Cancel / back |

**During MPV playback (in terminal):**

| Key | Action |
| --- | --- |
| `n` / `p` | Next / previous episode |
| `Space` | Pause / resume |
| `←` / `→` | Seek ∓5s |
| `↑` / `↓` | Seek ±60s |
| `q` | Quit playback (opens follow-up menu) |

### Flags

| Flag | Description |
| --- | --- |
| `-s`, `--series` | Group seasons/episodes and build an auto-advance playlist |
| `--anime` | Anime preset (implies `-s` and defaults provider to `nyaa`) |
| `-q`, `--quality VAL` | Prefer quality (e.g. `1080p`, `720p`, `4k`, `best`) |
| `--sub` / `--dub` | Prefer `SUB`/`DUAL` or `DUB`/`DUAL` releases |
| `-d`, `--download` | Download files instead of streaming |
| `-o`, `--output DIR` | Download destination folder (with `-d`) |
| `-a`, `--all-files` | Download all files without prompting (with `-d`) |
| `--overwrite` | Re-download existing files (with `-d`) |
| `-H`, `--history` | Open watch history (`--clear` to wipe, `--json` to export) |
| `-c`, `--continue` | Resume the most recently watched item directly |
| `-l`, `--list` | Print ranked search results table |
| `--pick N` | Select the Nth ranked result (1-based) |
| `--once` | Exit after playback instead of showing the follow-up menu |
| `--magnet URI` | Stream or download a magnet URI / infohash directly |
| `--season N`, `--episode N` | Jump directly to a season/episode (with `-s`) |
| `-P`, `--provider NAME` | Restrict providers (repeatable or comma-separated) |
| `--min-seeders N` | Minimum seeder filter |
| `-b`, `--buffer SIZE` | Memory buffer size (e.g. `256M`, `512M`, `1G`) |
| `-p`, `--player NAME` | Override player (`mpv` or `vlc`) |
| `--json` | Output search results or history as JSON |
| `--setup` | Automatically download TorrServer for your OS/arch |
| `--doctor` | Run environment diagnostics (`--network` tests providers) |
| `-U`, `--update` | Update `tream` |
| `-v`, `--verbose` | Write debug logs to the cache directory |
| `-h`, `--help` | Show help and exit |
| `-V`, `--version` | Show version |

---

## Install

`tream` runs on **Linux**, **macOS**, **Windows**, and **Android (Termux)**. After installing `tream`, run `tream --setup` (or answer yes when prompted) to fetch **TorrServer** automatically.

### Arch Linux & Arch-based

```sh
sudo pacman -S mpv python-pipx
paru -S torrserver-bin   # optional; or run `tream --setup` after installing
pipx install git+https://github.com/g1gowda123/tream.git
```

### Ubuntu / Debian

```sh
sudo apt update && sudo apt install -y mpv pipx
pipx ensurepath
pipx install git+https://github.com/g1gowda123/tream.git
tream --setup
```

### macOS

```sh
brew install mpv pipx
pipx install git+https://github.com/g1gowda123/tream.git
tream --setup
```

### Windows (PowerShell)

```powershell
winget install VideoLAN.VLC   # or install mpv and add it to PATH
pipx install git+https://github.com/g1gowda123/tream.git
tream --setup
```

### Android (Termux)

Install **mpv-android** or **VLC** on Android, then in Termux:

```sh
pkg update && pkg upgrade -y
pkg install -y python git
pip install git+https://github.com/g1gowda123/tream.git
tream --setup
```

### From Source

```sh
git clone https://github.com/g1gowda123/tream.git
cd tream
pipx install .
tream --setup
```

---

## Dependencies

- **Python** `>= 3.11` (`httpx`, `platformdirs`, `tomli-w`)
- **Player**: `mpv` (recommended, full IPC + keybind + subtitle support) or `vlc` (or `mpv-android` / `VLC` on Termux)
- **TorrServer**: installed via `tream --setup`, `torrserver-bin` (AUR), or placed on `PATH`

---

## Configuration

Config path:
- **Linux / Termux**: `~/.config/tream/config.toml`
- **macOS**: `~/Library/Application Support/tream/config.toml`
- **Windows**: `%APPDATA%\tream\config.toml`

```sh
tream config show
tream config get playback.buffer
tream config set playback.buffer 512M
tream config set search.providers "[yts, apibay, nyaa, knaben, 1337x]"
tream config path
tream config validate
```

Default `config.toml`:

```toml
[general]
player = "mpv"
torrserver_port = 8090
torrserver_binary = "torrserver"

[playback]
buffer = "256M"
preload_cache = 0
connections_limit = 800
enable_dht = true
prewarm = true
responsive_mode = true

[search]
providers = ["yts", "apibay", "nyaa", "knaben"]
max_results = 40
fuzzy = true
min_seeders = 0

[subtitles]
enabled = true
languages = ["en"]

[series]
auto_group = true
resume = true

[torznab]
url = ""
api_key = ""
```

Environment overrides: `TREAM_BUFFER`, `TREAM_PLAYER`, `TREAM_PORT`, `TREAM_TORRSERVER_BIN`.

---

## Updating & Uninstalling

```sh
tream -U                   # upgrade tream
pipx uninstall tream       # uninstall tream (remove ~/.config/tream and ~/.local/share/tream if desired)
```

---

## Troubleshooting

- **Missing binary or player**: run `tream --doctor` (or `tream --setup` to fetch TorrServer).
- **Port 8090 in use**: `tream config set general.torrserver_port 8095` (or `export TREAM_PORT=8095`).
- **Slow stream / buffering**: choose **Most stable** sort in the picker or pass `--min-seeders 10`.
- **Provider check**: run `tream --doctor --network`.

---

## Contributing & License

Contributions and new indexers are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md).
Licensed under the [MIT License](LICENSE).
