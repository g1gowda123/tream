# tream

Stream and download torrents straight from your terminal.

`tream` searches torrent indexers concurrently, lets you pick a release in a keyboard-driven terminal menu, and streams it directly into **MPV** or **VLC** via **TorrServer** — in RAM, with no browser or disk clutter.

## Features

- **Concurrent search** across YTS, Apibay, Nyaa, Knaben, 1337x, and Torznab (Jackett / Prowlarr)
- **Interactive picker** with pagination, resolution filter, and sorting (seeders, stability, size, quality, title)
- **Series & anime mode (`-s`)** with season/episode grouping, MPV playlists, auto-advance, and per-torrent resume
- **Terminal playback controls** (`n`/`p`/`q`/`Space`/arrows forwarded to MPV over IPC)
- **Follow-up session menu** (resume, next episode, pick another result, new search) without restarting TorrServer
- **Resumable downloads (`-d`)** using `.part` files and HTTP `Range` requests
- **Scriptable** via `--list`, `--pick`, `--json`, `--magnet`, `--once`, and `--doctor`

---

## Installation

Requires Python 3.11+, a media player (**MPV** or **VLC**), and **TorrServer**.

### Arch Linux & Arch-based
```bash
sudo pacman -S mpv python-pipx
paru -S torrserver-bin
pipx install git+https://github.com/g1gowda123/tream.git
```

### Ubuntu / Debian
```bash
sudo apt update && sudo apt install -y mpv pipx curl
mkdir -p ~/.local/bin
curl -L -o ~/.local/bin/torrserver https://github.com/YouROK/TorrServer/releases/latest/download/TorrServer-linux-amd64
chmod +x ~/.local/bin/torrserver
pipx ensurepath
pipx install git+https://github.com/g1gowda123/tream.git
```

### macOS
```bash
brew install mpv pipx
# Apple Silicon (use TorrServer-darwin-amd64 and /usr/local/bin/torrserver on Intel)
curl -L -o /opt/homebrew/bin/torrserver https://github.com/YouROK/TorrServer/releases/latest/download/TorrServer-darwin-arm64
chmod +x /opt/homebrew/bin/torrserver
pipx install git+https://github.com/g1gowda123/tream.git
```

### Windows (PowerShell)
```powershell
winget install VideoLAN.VLC
# Download TorrServer-windows-amd64.exe from https://github.com/YouROK/TorrServer/releases,
# rename to torrserver.exe, and place it on your PATH.
pipx install git+https://github.com/g1gowda123/tream.git
```

### Android (Termux)
Install **mpv-android** or **VLC** for playback, then in Termux:
```bash
pkg update && pkg upgrade -y
pkg install -y python git curl
curl -L -o "$PREFIX/bin/torrserver" https://github.com/YouROK/TorrServer/releases/latest/download/TorrServer-android-arm64
chmod +x "$PREFIX/bin/torrserver"
pip install git+https://github.com/g1gowda123/tream.git
```
*(Use `TorrServer-android-arm7` on 32-bit ARM devices.)*

### From source
```bash
git clone https://github.com/g1gowda123/tream.git
cd tream
pipx install .
```

Verify your setup:
```bash
tream --doctor
tream --doctor --network
```

---

## Usage

```bash
tream "blade runner"                 # search and stream interactively
tream                                # prompt for query
tream -s "jujutsu kaisen"            # series mode (episode picker + playlist)
tream -s "severance" --season 2 --episode 3
tream -d "ubuntu 24.04" ./isos       # download to folder (resumable .part files)
tream -h                             # watch history and resume
tream --magnet "magnet:?xt=urn:btih:..."
tream -U                             # self-update
```

### Scripting / Non-interactive

```bash
tream --list "dune" -P yts --min-seeders 10
tream --pick 1 "big buck bunny"
tream -d --pick 2 "ubuntu" -o ~/Downloads -a
tream --json "blade runner" | jq '.[0].magnet'
```

### Playback keys (in terminal)

| Key | Action |
| --- | --- |
| `n` / `p` | Next / previous episode |
| `Space` | Pause / resume |
| `←` / `→` | Seek ∓5s |
| `↑` / `↓` | Seek ±60s |
| `q` | Quit playback (opens follow-up menu) |

---

## Options

| Flag | Description |
| --- | --- |
| `-s`, `--series` | Group seasons/episodes and build an auto-advance playlist |
| `--anime` | Anime preset (implies `-s` and defaults provider to `nyaa`) |
| `-q`, `--quality VAL` | Prefer quality (e.g. `1080p`, `720p`, `4k`, `best`) |
| `--sub` / `--dub` | Prefer `SUB`/`DUAL` or `DUB`/`DUAL` releases |
| `-d`, `--download` | Download files instead of streaming |
| `-o`, `--output DIR` | Download destination directory (with `-d`) |
| `-a`, `--all-files` | Download all files without prompting (with `-d`) |
| `--overwrite` | Re-download existing files (with `-d`) |
| `-H`, `--history` | Open watch history (`--clear` to wipe, `--json` to export) |
| `-c`, `--continue` | Resume the most recently watched item directly |
| `-l`, `--list` | Print ranked search results table |
| `--pick N` | Select the Nth ranked result (1-based) |
| `--once` | Exit after playback instead of showing the follow-up menu |
| `--magnet URI` | Stream or download a magnet URI / infohash directly |
| `--season N`, `--episode N` | Jump straight to a season/episode (with `-s`) |
| `-P`, `--provider NAME` | Restrict providers (repeatable or comma-separated) |
| `--min-seeders N` | Minimum seeder filter |
| `-b`, `--buffer SIZE` | Memory buffer size (e.g. `256M`, `512M`, `1G`) |
| `-p`, `--player NAME` | Override player (`mpv` or `vlc`) |
| `--json` | JSON output for search or history |
| `--setup` | Automatically download the TorrServer binary for your OS/arch |
| `--doctor` | Run environment checks (`--network` also probes providers) |
| `-U`, `--update` | Update `tream` |
| `-v`, `--verbose` | Write debug logs to the cache directory |
| `-h`, `--help` | Show help message and exit |
| `-V`, `--version` | Show version |

---

## Configuration

Config path:
- **Linux / Termux**: `~/.config/tream/config.toml`
- **macOS**: `~/Library/Application Support/tream/config.toml`
- **Windows**: `%APPDATA%\tream\config.toml`

```bash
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

## Troubleshooting

- **Missing binary or player**: run `tream --doctor` to see what's missing and where `tream` looked.
- **Port 8090 in use**: `tream config set general.torrserver_port 8095` (or `export TREAM_PORT=8095`).
- **Metadata timeout / slow stream**: pick a well-seeded release (`--min-seeders 10`) or sort by **Most stable** in the picker.

---

## Contributing

Contributions and new indexers are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE)
