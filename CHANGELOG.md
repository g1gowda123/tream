# Changelog

## 2.1.1
- Skipped redundant TorrServer `POST /settings` restarts when configuration already matches (`~3.6s` faster startup), moved torrent-bundled subtitle downloads off the critical path for MPV, and eliminated duplicate byte-0 HTTP prewarm requests.
- Fixed MPV IPC response desynchronization on async events (`request_id` matching), delayed `sub-add` until MPV finishes opening the stream (`track-list/count > 0`), and tracked live `playlist-pos` during playback so playlist auto-advance saves the actual episode watched.
- Fixed single-video movies with `.srt`/`.jpg`/sample extras being misclassified as series sessions, and filtered sample videos when grouping episodes.
- Enabled `/` live menu filtering across all ranked results (with multi-word matching) rather than only the current 10-item page.
- Added download destination path-traversal sanitization, 12s per-provider search timeout cap, accurate 1337x block reporting, `Ctrl+C` cleanup for `-H`/`-c`/`--setup`, and `tream --doctor` / `--setup` hint fixes.

## 2.1.0
- Replaced `Most stable` (`throughput_score`) with a bitrate-margin and saturating-swarm stability model (parsing season/episode ranges on batch packs, saturating diminishing seeder returns, weighting leecher contention, and penalizing oversized single episodes linearly).
- Increased MPV underrun buffer recovery (`--cache-pause-wait=6`) so borderline swarms buffer cleanly instead of micro-stuttering every 2–4 seconds.

## 2.0.2
- Eliminated subtitle blocking at startup: OpenSubtitles REST now fetches asynchronously in the background after MPV launches and hot-loads via IPC (`sub-add`), preserving embedded subtitle tracks.
- Warmed TorrServer silently in a background thread once search results arrive (so zero startup time is wasted on empty searches while DHT initializes during torrent selection), and expanded default trackers.

## 2.0.1
- Surfaced silent provider timeouts/failures via `last_error` in `search_all`.
- Resolved `hd` / `fhd` quality aliases in `-q/--quality` filtering and excluded menu control rows from `1`–`9` quick-pick shortcuts.
- Forwarded `is_series` on follow-up history searches, routed finished single-file episodes to search for the next episode, downloaded TorrServer from direct release URLs first (avoiding GitHub API rate limits), and added auto-setup prompting to `download_magnet`.

## 2.0.0
- Promoted release status to **Beta** (`v2.0.0`) with major CLI, UI, and playback overhaul.
- Standardized `-h`/`--help`, moved history to `-H`/`--history`, and added `-c`/`--continue`, `-q`/`--quality`, `--sub`, `--dub`, `--anime`, and `--setup` (TorrServer auto-installer).
- Added `/` live type-to-filter and `1`–`9` quick-pick shortcuts to terminal menus.
- Deferred TorrServer startup until playback starts, added search spinner and provider-failure notices, and fixed season resume matching, `v2` episode revision parsing, full-season MPV playlists (`--playlist-start`), `"Pick another episode"`, Windows IPC arrows, and visible keybind hints.

## 1.0.12
- Renamed the `stable` sort label to `Most stable`.

## 1.0.11
- Enabled subtitles (`subtitles.enabled = true`) by default in config, runtime checks, and `tream --doctor`.

## 1.0.10
- Fixed subtitle fetching in `utils/subtitles.py` using the unauthenticated OpenSubtitles legacy REST endpoint (with gzip decompression and release-tag stripping) instead of the `403` v1 endpoint.
- Auto-detected and loaded `.srt`/`.ass`/`.ssa`/`.vtt` subtitle files bundled inside torrents.
- Skipped blind Episode-1 prewarming on multi-episode packs when no resume/forced episode is set.

## 1.0.9
- Added `knaben` provider (`api.knaben.org/v1`) to default search sources for multi-tracker coverage and live scraped seeder counts.
- Removed initial `--cache-pause-initial=yes` delay in MPV (`--cache-pause-initial=no --cache-pause-wait=2`) so the first frame displays immediately.
- Sped up TorrServer teardown on quit (`0.4s` SIGTERM timeout before SIGKILL, since TorrServer runs in RAM).

## 1.0.8
- Added `SUB`/`DUB`/`DUAL`/`RAW` tag detection (`SearchResult.audio_sub`), visible row badges, a `[Filter Sub/Dub]` picker filter, and an `Audio` column in `--list`.
- Reordered picker rows so size, seeders, quality, and sub/dub tags appear before the title instead of getting truncated.
- Added live `SIGWINCH` terminal resize redraw and a wrapped full-title detail footer in interactive menus.

## 1.0.7
- Launch **mpv-android** (`is.xyz.mpv/.MPVActivity`) and **VLC for Android** directly via `am start` on Termux instead of opening the browser.

## 1.0.6
- Updated `YTSProvider` to the active `movies-api.accel.li` endpoint with `yts.pw` / `yts.lt` / `yts.bz` fallbacks.
- Added Nyaa mirror fallback (`nyaa.iss.ink`, `nyaa.eu`) with stdlib `HTMLParser` when `nyaa.si` RSS is unreachable.

## 1.0.5
- Added **Best throughput / most stable** (`stable`) sort mode to the interactive picker.

## 1.0.4
- Made picker prompt/selection indicators high-contrast bold green across dark terminal themes.
- Healed zeroed TorrServer peer/retracker defaults (`RetrackersMode`, `DefaultTrackers`, `EnableLPD`) when configuring TorrServer.
- Added `--cache-pause-initial=yes` and `--cache-pause-wait=3` to MPV flags to prevent `Cache: 0s` micro-stuttering.

## 1.0.3
- Replaced `typer`, `rich`, `questionary`, and `beautifulsoup4` with stdlib `argparse`, `html.parser`, and a lightweight ANSI/termios/msvcrt UI (`~46 MB` → `~3.5 MB` installed).
- Added **Smallest size** (`size_asc`) sort mode and `uv tool` upgrade detection.

## 1.0.2
- Made `rapidfuzz` optional with a stdlib `difflib` fallback for pure-Python installs on Android/Termux.
- Fixed `termux-open-url` series playback by unwrapping `.m3u` playlist URLs.
- Updated `README.md` platform setup instructions.

## 1.0.1
- Removed oversized `--stream-buffer-size` from MPV flags, lowered `preload_cache` default to `0`, enabled `ResponsiveMode`, pooled TorrServer HTTP connections, and added prewarming for movies.

## 1.0.0
- Initial full release: session follow-up menu, live terminal playback controls, series/anime auto-grouping & resume, resumable `.part` downloads, interactive picker sorting/filtering, `tream config`, and `tream --doctor`.
