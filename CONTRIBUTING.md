# Contributing to tream

Thanks for helping improve `tream`. Keep changes small, focused, and well-tested — and avoid adding heavy runtime dependencies (the whole install is intentionally pure-Python and under ~4 MB).

## Development setup

```bash
git clone https://github.com/g1gowda123/tream.git
cd tream
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
pytest -q
```

## Project layout

```text
src/tream/
  main.py                  CLI entry point (argparse)
  commands/                watch, download, history, config_cmd, doctor, update
  core/                    config, search, torrserver, player, series
  providers/               yts, apibay, nyaa, x1337, torznab, base
  utils/                   ui, picker, magnet, fuzzy, cache, logging, subtitles
  templates/               default_config.toml
tests/                     pytest suite
```

## Adding a search provider

1. Create `src/tream/providers/<name>.py` subclassing `SearchProvider` in `src/tream/providers/base.py`.
2. Implement `async def search(self, query: str) -> list[SearchResult]`. Use `httpx.AsyncClient` and stdlib parsers (`xml.etree`, `html.parser`, `json`).
3. Register the provider in `_PROVIDER_SPECS` inside `src/tream/core/search.py` (lazy-loaded by module path).
4. Add unit tests using `httpx.MockTransport` in `tests/test_providers.py`.

## Pull request checklist

- Run `pytest -q` and ensure all tests pass.
- Do not introduce compiled (C/Rust) mandatory dependencies or extra external runtime libraries unless strictly necessary.
- Keep README and `--help` output in sync with any new flags or config keys.
