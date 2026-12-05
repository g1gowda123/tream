# tream

Fast, frictionless torrent streaming and downloading from the terminal.

Inspired by the simplicity of `ani-cli`, **tream** searches torrent indexers concurrently, lets you pick a release in a clean terminal UI, and streams straight into **MPV** or **VLC** via **TorrServer**—no browser, no ads, no disk clutter, and a tiny pure-Python footprint (~3.5 MB total with only `httpx`, `platformdirs`, and `tomli-w`).

### Features
- **Concurrent search**: YTS, Apibay, Nyaa, 1337x (opt-in via config or `-P`), and custom Torznab (Jackett/Prowlarr)
- **Interactive picker**: pagination, resolution filtering (`2160P`/`1080P`/`720P`), and sorting (seeders, size, quality, title)
- **Series & anime mode (`-s`)**: auto-groups seasons/episodes, builds MPV playlists with auto-advance, and tracks `(resume MM:SS)` per torrent
- **Live terminal controls**: control MPV (`n`/`p`/`q`/`Space`/arrows) straight from the terminal without focusing the video window
- **Session follow-up menu**: resume, jump to next episode, pick another result, or start a new search without restarting TorrServer
- **Resumable downloads (`-d`)**: downloads to `.part` files with HTTP `Range` resume and multi-file selection
- **Scripting ready**: `--list`, `--pick N`, `--json`, `--magnet`, `--once`, and `--doctor` diagnostics

---

## Installation

### Platform Setup (Player + TorrServer + tream)

- **Arch Linux / CachyOS**:
  ```bash
  sudo pacman -S mpv python-pipx
  paru -S torrserver-bin   # or: yay -S torrserver-bin
  pipx install git+https://github.com/g1gowda123/tream.git
  ```
- **Ubuntu / Debian**:
  ```bash
  sudo apt update && sudo apt install -y mpv pipx curl
  mkdir -p ~/.local/bin
  curl -L -o ~/.local/bin/torrserver https://github.com/YouROK/TorrServer/releases/latest/download/TorrServer-linux-amd64
  chmod +x ~/.local/bin/torrserver
  pipx ensurepath
  pipx install git+https://github.com/g1gowda123/tream.git
  ```
  *(Use `TorrServer-linux-arm64` on ARM64 Linux, and restart your shell if `~/.local/bin` wasn't on `PATH` yet.)*
- **macOS (Homebrew)**:
  ```bash
  brew install mpv pipx
  # Apple Silicon (arm64); for Intel Macs use TorrServer-darwin-amd64 and /usr/local/bin/torrserver
  curl -L -o /opt/homebrew/bin/torrserver https://github.com/YouROK/TorrServer/releases/latest/download/TorrServer-darwin-arm64
  chmod +x /opt/homebrew/bin/torrserver
  pipx install git+https://github.com/g1gowda123/tream.git
  ```
- **Windows 10/11 (PowerShell)**:
  ```powershell
  # Install VLC or MPV (mpv.io) and ensure it is on PATH:
  winget install VideoLAN.VLC
  # Download TorrServer-windows-amd64.exe from https://github.com/YouROK/TorrServer/releases,
  # rename it to torrserver.exe, and place it in a folder on your PATH.
  pipx install git+https://github.com/g1gowda123/tream.git
  ```
- **Android (Termux)**:
  1. Install **mpv-android** or **VLC for Android** (from Play Store or F-Droid).
     > Do **not** `pkg install mpv` inside Termux unless you use Termux:X11 — without Termux `mpv`, `tream` automatically hands streams off to your Android player via `termux-open-url`.
  2. Run in Termux:
     ```bash
     pkg update && pkg upgrade -y
     pkg install -y python git termux-tools curl
     curl -L -o "$PREFIX/bin/torrserver" https://github.com/YouROK/TorrServer/releases/latest/download/TorrServer-android-arm64
     chmod +x "$PREFIX/bin/torrserver"
     pip install git+https://github.com/g1gowda123/tream.git
     ```
     *(Use `TorrServer-android-arm7` on 32-bit ARM devices. If you already run the TorrServer Android app on port `8090`, you can skip the `curl` step.)*

- **From Local Clone**:
  ```bash
  git clone https://github.com/g1gowda123/tream.git
  cd tream
  pipx install .
  ```

Verify your setup with the built-in diagnostics:

```bash
tream --doctor           # checks TorrServer, player, config, providers
tream --doctor --network # also tests provider connectivity
```

*(Requires Python 3.11+. Optional extras: `pipx inject tream subliminal` for auto-subtitles, or `pipx inject tream rapidfuzz` for C++-accelerated fuzzy matching.)*

---

## Quickstart & Usage

The command name is `tream`. Subcommands and modifiers are accessible as clean root flags.

### 1. Stream Movies & Releases
Search across enabled indexers (YTS, Apibay, Nyaa, 1337x, Torznab) and pick interactively:
```bash
tream bladerunner
```

Run `tream` with no arguments and it will prompt for a query:
```bash
tream
# ? Search: severance
```

The picker supports paging (`[>> Next Page]`), **resolution filtering**, and **sorting** (seeders, best throughput/stability, largest/smallest size, best resolution, title) without leaving the prompt.

### 2. Stream Series & Anime with Episode Grouping (`-s`)
Automatically detect seasons and episodes (e.g. `S01E01`, `1x01`, `Ep 01`, `Show - 01`), pick your episode, and auto-advance playback across the season. Episodes you started before show a `(resume 12:34)` marker:
```bash
tream -s jujutsu kaisen
tream -s "the bear" --buffer 1G
```

Torrents with multiple seasons show a single episode list (with `── Season N ──` separators) so you can jump straight to any episode; single-season torrents with one episode skip the picker entirely.

Skip the prompts with explicit season/episode numbers:
```bash
tream -s "severance" --season 2 --episode 3
```

### 3. Playback Session & Fast Start
When the player closes, tream does not exit — an interactive follow-up menu appears instead:

- **Resume from 07:12** — continue where you stopped
- **Next episode: S01E04** — jump straight to the next one (series)
- **Pick another result** — back to the same search results, no new search
- **New search** — search for something else
- **Quit tream**

TorrServer keeps running between playbacks and the torrent stays loaded, so replaying, grabbing the next episode, or switching results starts almost immediately. Add `--once` to exit right after playback ends (handy for scripts).

**Live controls while playing** — no need to focus the mpv window; just type in the terminal:

| Key | Action |
| --- | --- |
| `n` | Next episode |
| `p` | Previous episode |
| `q` | Quit playback (returns to the follow-up menu) |
| `Space` | Pause / resume |
| `←` / `→` | Seek ∓5s |
| `↑` / `↓` | Seek ±60s |

(These are forwarded to mpv over its IPC socket, so mpv's own keyboard shortcuts keep working when its window is focused.)

tream also trims time-to-first-frame: torrent metadata is polled immediately (no fixed startup sleep), `playback.preload_cache` defaults to `0` (so TorrServer streams immediately into mpv's cache rather than pre-buffering a percentage of `buffer` first), `playback.responsive_mode` streams partial pieces right away, and `playback.prewarm` starts fetching piece 0 while you pick an episode in `-s` mode or while the player initializes for movies.

### 4. Download Torrents (`-d`)
Search, choose a result, and download files directly to a folder with a live progress bar showing transferred bytes, rate, and ETA:
```bash
tream -d bladerunner ~/Downloads
tream -d "ubuntu 24.04" ./isos
tream -d "dune part two" -o ~/Movies      # explicit output folder
```

Multi-file torrents show a file picker (all files pre-selected, `space` toggles, `a` selects all). Other download niceties:

- **Resumable downloads**: interrupted files are kept as `<name>.part` and automatically continue (via HTTP Range requests) the next time you run the same command.
- **Skip completed files**: files whose size already matches are skipped.
- `-a/--all-files` downloads everything without prompting (great for scripting).
- `--overwrite` forces a fresh download even when files exist.
- The last positional argument is only treated as a folder when it looks like a path, so `tream -d "dune part two"` searches the full title instead of treating `two` as a directory.

### 5. Watch History & Resume (`-h`)
View your recent streams, timestamps, and playback positions, and resume with a single keypress:
```bash
tream -h            # interactive picker
tream -h --clear    # wipe watch history
tream -h --json     # machine-readable history
```

### 6. Direct Magnets & Infohashes (`--magnet`)
Stream or download a magnet link (or bare 40-char hex / 32-char base32 infohash) without searching. A lone magnet/infohash argument is auto-detected too:
```bash
tream --magnet "magnet:?xt=urn:btih:..." "Optional Title"
tream e36780c888d30e52516fa8a4f02fa5ac143cebb2
tream -d --magnet "magnet:?xt=urn:btih:..." ~/Downloads
tream -s --magnet "magnet:?xt=urn:btih:..." --season 1 --episode 5
```

### 7. Non-Interactive & Scripting
```bash
tream --list "blade runner"                 # print a ranked results table
tream --list "dune" -P yts --min-seeders 5  # only YTS, at least 5 seeders
tream --pick 1 "big buck bunny"             # stream the top-ranked result
tream -d --pick 2 "ubuntu" ./isos           # download the 2nd result, no prompts
tream --json "blade runner" | jq '.[0].magnet'
tream --json "blade runner" -P yts -P apibay
```

`--pick N` selects the Nth row printed by `--list` (1-based), making the whole flow usable from scripts and aliases. When stdin is not a terminal, tream never hangs on a prompt—it tells you to use `--pick`/`--list` instead.

### 8. Self-Update (`-U`)
Detects your installation method (git, pipx, or pip) and updates to the latest version:
```bash
tream -U
```

### 9. Environment Diagnostics (`--doctor`)
Runs a full environment checklist: Python version, config validity, writable directories, TorrServer binary and startup, media player, enabled providers (with `--network`, live connectivity), and subtitles:
```bash
tream --doctor
tream --doctor --network
```

### 10. Buffer Size Override (`--buffer` / `-b`)
Configure memory cache size passed to both TorrServer and the player demuxer:
```bash
tream "dune 2" --buffer 512M
tream -s severance -b 1G
```

### 11. Player Selection (`--player` / `-p`)
Override player for a run:
```bash
tream avatar --player vlc
tream avatar --player mpv
```

### 12. Configuration Management (`tream config`)
```bash
tream config show              # effective config table (env overrides highlighted)
tream config show --json       # effective config as JSON
tream config get playback.buffer
tream config set playback.buffer 512M   # validated before writing
tream config set search.providers "[yts, apibay, nyaa]"
tream config path              # where config, history, resume and logs live
tream config validate          # syntax + schema check
tream config edit
tream config reset             # restore defaults (asks first)
```

---

## Option Reference

| Flag | Description |
| --- | --- |
| `-s`, `--series` | Series mode: group episodes, episode picker, season auto-advance |
| `-d`, `--download` | Download instead of streaming |
| `-o`, `--output DIR` | Download folder (with `-d`) |
| `-a`, `--all-files` | With `-d`: download every file without prompting |
| `--overwrite` | With `-d`: re-download files even if they exist |
| `-h`, `--history` | Watch-history picker / resume |
| `--clear` | With `-h`: clear watch history |
| `-U`, `--update` | Self-update |
| `--doctor` | Environment diagnostics |
| `--network` | With `--doctor`: test provider connectivity |
| `-l`, `--list` | Print ranked results as a table |
| `--pick N` | Select the Nth ranked result non-interactively |
| `--once` | Exit after playback instead of showing the follow-up menu |
| `--magnet URI` | Stream/download a magnet or infohash directly |
| `--season N` | With `-s`: play this season without prompting |
| `--episode N` | With `-s`: play this episode without prompting |
| `-P`, `--provider NAME` | Restrict providers for this run (repeatable/comma-separated) |
| `--min-seeders N` | Hide results below N seeders |
| `-b`, `--buffer SIZE` | Buffer override (`256M`, `512M`, `1G`, …) |
| `-p`, `--player NAME` | Player override (`mpv` or `vlc`) |
| `--json` | JSON output for search results / history |
| `-v`, `--verbose` | Write debug logs to the cache directory |
| `-V`, `--version` | Print version |
| `--help` | Show help |

Options may appear before or after the query, e.g. `tream "dune 2" --buffer 1G`.

### Exit Codes

| Code | Meaning |
| --- | --- |
| `0` | Success (or the user cancelled cleanly) |
| `1` | No results, invalid input, or a failure (metadata timeout, download errors, …) |
| `130` | Interrupted with Ctrl+C |

---

## Configuration

Configuration is stored in standard cross-platform paths:

- **Linux / Termux**: `~/.config/tream/config.toml`
- **macOS**: `~/Library/Application Support/tream/config.toml`
- **Windows**: `%APPDATA%\tream\config.toml`

Default configuration:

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
providers = ["yts", "apibay", "nyaa"]
max_results = 20
fuzzy = true
min_seeders = 0

[subtitles]
enabled = false
languages = ["en"]

[series]
auto_group = true
resume = true

[torznab]
url = ""
api_key = ""
```

### Environment Variable Overrides

Environment variables take highest precedence (`tream config show` marks them):
- `TREAM_BUFFER`: override default buffer size (e.g. `512M`, `1G`)
- `TREAM_PLAYER`: override default player (`mpv` or `vlc`)
- `TREAM_PORT`: override TorrServer HTTP port
- `TREAM_TORRSERVER_BIN`: custom TorrServer executable path

---

## Troubleshooting

### 0. Run `tream --doctor` first
It checks your Python, config, directories, TorrServer binary/startup, media player, and providers, and tells you exactly what to fix.

### 1. `TorrServer binary not found`
**Issue**: tream could not locate `torrserver` in `PATH` or standard locations.

**Solution**:
1. Download the pre-built binary for your platform from [TorrServer Releases](https://github.com/YouROK/TorrServer/releases).
2. Move it to a folder in your `PATH` (such as `/usr/local/bin` on Linux/macOS, or Windows PATH), and ensure execute permissions (`chmod +x torrserver`).
3. Alternatively, point tream directly to your binary location:
   ```bash
   tream config set general.torrserver_binary /path/to/torrserver
   ```
   or via environment variable:
   ```bash
   export TREAM_TORRSERVER_BIN=/path/to/torrserver
   ```

### 2. `No media player found`
**Issue**: Neither MPV nor VLC was detected in your PATH.

**Solution**:
- Install MPV (recommended) or VLC:
  - Debian/Ubuntu: `sudo apt install mpv`
  - Arch Linux: `sudo pacman -S mpv`
  - macOS: `brew install mpv`
  - Windows: `winget install VideoLAN.VLC` (or install MPV from `mpv.io` and add it to `PATH`)
  - Android: install **mpv-android** or **VLC for Android**, and set `tream config set general.player termux-open-url` if Termux's CLI `mpv` is also installed
- If using an unusual installation directory:
  ```bash
  tream config set general.player /path/to/mpv
  ```

### 3. Port Conflict on 8090
If port 8090 is in use by another service on your machine:
```bash
tream config set general.torrserver_port 8095
# Or via environment variable:
export TREAM_PORT=8095
```

### 4. `metadata timeout; torrent has no active seeders`
Nothing is wrong with your setup—the chosen torrent simply has no reachable peers. Pick another result (`tream --list` shows seeder counts) or raise the seeder floor: `tream --min-seeders 10 "query"`.

### 5. A download was interrupted
Just re-run the exact same download command. tream keeps partial files as `.part` and resumes with an HTTP Range request; files that already finished are skipped.

### 6. Playback takes a long time to start
The pause between `Playing:` and the video is a mix of mpv start-up (your `mpv.conf`, shader profiles, window creation) and torrent warm-up (finding peers and fetching the first pieces). Resuming from a timestamp adds extra delay because the player must seek to a random offset, which needs index/data pieces from the middle of the file. You can nudge the torrent side:

```bash
tream "query" --min-seeders 10             # avoid poorly-seeded torrents
tream config set playback.preload_cache 0  # don't pre-buffer % of CacheSize before streaming (default 0)
tream config set playback.responsive_mode true  # stream partial pieces immediately (default true)
tream config set playback.enable_dht true  # find more peers (default on)
```

`playback.prewarm` (default `true`) starts fetching piece 0 while the player opens (or while you pick in `-s` mode). If start-up stays slow with any player, check your mpv configuration (`mpv --no-config <url>` is a quick baseline — heavy shaders/profiles add GPU startup time) and prefer well-seeded releases.

---

## License

MIT License. Copyright (c) 2026 g1gowda123.
