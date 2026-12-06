# Contributing to tream

Thanks for contributing to `tream`. Keep changes focused, tested, and lightweight — avoid adding heavy or compiled runtime dependencies.

## Development setup

```bash
git clone https://github.com/g1gowda123/tream.git
cd tream
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
pytest -q
```

## Codebase structure

```text
src/tream/
  main.py                  CLI entry point (argparse, routes flags and `config`)
  commands/
    watch.py               Streaming session loop, prewarm, movie/series flows
    download.py            File picker and resumable HTTP Range downloader
    history.py             Watch history storage and replay picker
    config_cmd.py          `tream config` subcommands and schema validation
    doctor.py              `tream --doctor` environment and provider checks
    update.py              `tream -U` self-updater (git, pipx, uv tool, pip)
  core/
    config.py              TOML config loading, defaults, and env var overrides
    search.py              Concurrent provider dispatch, deduplication, ranking
    torrserver.py          TorrServer lifecycle and REST API client
    player.py              MPV/VLC/Termux launcher, MPV IPC socket, key listener
    series.py              Episode filename parser, season grouping, playlist/resume
  providers/
    base.py                `SearchProvider` ABC and `SearchResult` dataclass
    yts.py                 YTS JSON API (with domain fallbacks)
    apibay.py              Apibay JSON API
    nyaa.py                Nyaa RSS + HTML mirror fallback
    knaben.py              Knaben multi-tracker JSON API (with live seed counts)
    x1337.py               1337x HTML scraper (`html.parser`)
    torznab.py             Jackett / Prowlarr Torznab XML feed
  utils/
    ui.py                  ANSI markup, tables, progress bar, arrow-key menus
    picker.py              Interactive search result pagination, filter, and sort
    magnet.py              Magnet/infohash parsing and default tracker list
    fuzzy.py               Fuzzy title scorer (`rapidfuzz` if present, else `difflib`)
    cache.py               Byte-size parsing and formatting helpers
    logging.py             Stderr status output, spinner, verbose log file setup
    subtitles.py           Optional subtitle fetching (`subliminal` / OpenSubtitles)
  templates/
    default_config.toml    Default user configuration template
tests/                     pytest unit tests (mocked HTTP, subprocess, and CLI)
```

### Request flow

1. `main.py` parses arguments and dispatches to a command (`watch`, `download`, `history`, `config_cmd`, `doctor`, or `update`).
2. `core/search.py` queries enabled `providers/` concurrently via `asyncio`, deduplicates by infohash, and ranks by seeder count and fuzzy score.
3. `utils/picker.py` / `utils/ui.py` renders the interactive terminal picker.
4. `core/torrserver.py` starts TorrServer (or reuses a running instance), adds the magnet, waits for `file_stats`, and serves an HTTP stream URL.
5. `core/player.py` launches MPV/VLC against that stream URL and tracks playback position over MPV's JSON IPC socket.

## Adding a search provider

1. Create `src/tream/providers/<name>.py` subclassing `SearchProvider` (`src/tream/providers/base.py`).
2. Implement `async def search(self, query: str) -> list[SearchResult]` using `httpx.AsyncClient` and stdlib parsers (`json`, `xml.etree.ElementTree`, `html.parser`).
3. Register it in `_PROVIDER_SPECS` in `src/tream/core/search.py`.
4. Add unit tests with `httpx.MockTransport` in `tests/test_providers.py`.

## Pull request checklist

- Run `pytest -q` and make sure all tests pass.
- Keep `README.md` and `--help` output updated for any new flags or config keys.
- Avoid introducing mandatory compiled dependencies or extra external runtime libraries.
