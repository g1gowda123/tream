from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from tream.commands.download import (
    _partial_path,
    _sort_files_for_selection,
    resolve_download_target,
)
from tream.main import run_cli
from tream.providers.base import SearchResult
from tream.utils.magnet import looks_like_torrent_ref
from tream.utils.picker import pick_by_index, sort_results


def _invoke_cli(args, runner=run_cli):
    buf = io.StringIO()
    with redirect_stdout(buf), redirect_stderr(buf):
        code = runner(args)
    return SimpleNamespace(exit_code=code, output=buf.getvalue())

HASH_A = "e36780c888d30e52516fa8a4f02fa5ac143cebb2"
HASH_B = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"


def _result(title: str, seeders: int, size: int = 1024, quality: str = "1080P") -> SearchResult:
    return SearchResult(
        title=title,
        magnet=f"magnet:?xt=urn:btih:{HASH_A}",
        infohash=HASH_A,
        size=size,
        seeders=seeders,
        leechers=1,
        provider="test",
        quality=quality,
        category="Movies",
    )


# ---------------------------------------------------------------------------
# Download target resolution
# ---------------------------------------------------------------------------

def test_resolve_download_target_multiword_query_keeps_words():
    query, folder = resolve_download_target(["dune", "part", "two"])
    assert query == "dune part two"
    assert folder == Path.cwd()


def test_resolve_download_target_path_like_last_arg():
    query, folder = resolve_download_target(["ubuntu", "./isos"])
    assert query == "ubuntu"
    assert folder == Path("./isos").expanduser()


def test_resolve_download_target_existing_directory(tmp_path):
    query, folder = resolve_download_target(["the bear", str(tmp_path)])
    assert query == "the bear"
    assert folder == tmp_path


def test_resolve_download_target_explicit_output():
    query, folder = resolve_download_target(["dune"], explicit="/tmp/out")
    assert query == "dune"
    assert folder == Path("/tmp/out")


def test_partial_path_has_part_suffix():
    assert _partial_path(Path("/a/b/movie.mkv")).name == "movie.mkv.part"


def test_sort_files_for_selection_prefers_video_and_size():
    files = [
        {"id": 1, "path": "readme.nfo", "length": 10},
        {"id": 2, "path": "b.mkv", "length": 100},
        {"id": 3, "path": "a.mkv", "length": 900},
    ]
    ordered = _sort_files_for_selection(files)
    assert [f["id"] for f in ordered] == [3, 2, 1]


# ---------------------------------------------------------------------------
# Picker helpers
# ---------------------------------------------------------------------------

def test_pick_by_index_is_one_based():
    results = [_result("first", 5), _result("second", 1)]
    assert pick_by_index(results, 1).title == "first"
    assert pick_by_index(results, 2).title == "second"


def test_pick_by_index_out_of_range():
    results = [_result("only", 5)]
    with pytest.raises(IndexError):
        pick_by_index(results, 0)
    with pytest.raises(IndexError):
        pick_by_index(results, 2)


def test_sort_results_modes():
    low = _result("low", seeders=1, size=2048, quality="720P")
    high = _result("high", seeders=50, size=1024, quality="2160P")
    unknown_size = _result("unknown", seeders=100, size=0, quality="1080P")
    original = [low, high]

    assert sort_results([low, high], "seeders")[0] is high
    assert sort_results([low, high], "size")[0] is low
    assert [r.title for r in sort_results([low, unknown_size, high], "size_asc")] == [
        "high",
        "low",
        "unknown",
    ]
    assert sort_results([low, high], "quality")[0] is high
    assert sort_results([low, high], "title")[0] is high  # "high" < "low" alphabetically
    assert original == [low, high]  # input order must not be mutated


def test_sort_results_stable_throughput():
    congested_huge = SearchResult(
        title="huge-congested",
        magnet=f"magnet:?xt=urn:btih:{HASH_A}",
        infohash=HASH_A,
        size=10 * 1024**3,
        seeders=40,
        leechers=200,
        provider="test",
        quality="2160P",
        category="Movies",
    )
    healthy_compact = SearchResult(
        title="healthy-compact",
        magnet=f"magnet:?xt=urn:btih:{HASH_B}",
        infohash=HASH_B,
        size=int(1.5 * 1024**3),
        seeders=30,
        leechers=2,
        provider="test",
        quality="1080P",
        category="Movies",
    )
    dead = _result("dead", seeders=0, size=500 * 1024**2)

    ordered = sort_results([dead, congested_huge, healthy_compact], "stable")
    assert [r.title for r in ordered] == ["healthy-compact", "huge-congested", "dead"]


def test_quality_rank_orders_resolutions():
    from tream.utils.picker import quality_rank

    assert quality_rank("2160P") > quality_rank("1080P") > quality_rank("720P") > quality_rank("480P")
    assert quality_rank("4K") == 2160
    assert quality_rank("Unknown") == 0
    assert quality_rank("") == 0


# ---------------------------------------------------------------------------
# Magnet detection
# ---------------------------------------------------------------------------

def test_looks_like_torrent_ref():
    assert looks_like_torrent_ref(f"magnet:?xt=urn:btih:{HASH_A}")
    assert looks_like_torrent_ref(HASH_A)
    assert looks_like_torrent_ref("M2HLBEGSNDBTZ7BHP3TVVWZO2ZZZZZZZ")
    assert not looks_like_torrent_ref("blade runner")
    assert not looks_like_torrent_ref("")


# ---------------------------------------------------------------------------
# Episode lookup
# ---------------------------------------------------------------------------

def test_find_episode_across_seasons():
    from tream.core.series import EpisodeInfo, find_episode

    seasons = {
        1: [EpisodeInfo(file_id=1, path="a.mkv", season=1, episode=1, size=0, title="a")],
        2: [EpisodeInfo(file_id=2, path="b.mkv", season=2, episode=5, size=0, title="b")],
    }
    assert find_episode(seasons, 2, 5).file_id == 2
    assert find_episode(seasons, None, 5).season == 2
    assert find_episode(seasons, 1, 5) is None
    assert find_episode(seasons, None, 99) is None


# ---------------------------------------------------------------------------
# Search filters
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_search_all_min_seeders(monkeypatch):
    from tream.core import search as search_mod

    class FakeProvider:
        name = "fake"

        async def search(self, query):
            return [_result("weak", seeders=2), _result("strong", seeders=30)]

    monkeypatch.setattr(search_mod, "get_enabled_providers", lambda cfg=None, providers_override=None: [FakeProvider()])
    results = await search_mod.search_all("x", {"search": {"fuzzy": False, "min_seeders": 10}})
    assert [r.title for r in results] == ["strong"]


def test_get_enabled_providers_override():
    from tream.core.search import get_enabled_providers

    providers = get_enabled_providers({"search": {"providers": []}}, providers_override=["yts"])
    assert [p.name for p in providers] == ["yts"]


# ---------------------------------------------------------------------------
# Resumable downloads
# ---------------------------------------------------------------------------

class _FakeStreamResponse:
    def __init__(self, chunks, status_code=200, headers=None):
        self._chunks = chunks
        self.status_code = status_code
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def iter_bytes(self, chunk_size=65536):
        yield from self._chunks


class _FakeClient:
    def get_stream_url(self, infohash, file_id=None, filename=""):
        return "http://127.0.0.1:8090/stream/fake"


def _fake_stream_factory(responses):
    """Return an httpx.stream replacement that pops responses in order."""
    calls = []

    def _stream(method, url, **kwargs):
        calls.append({"url": url, "headers": kwargs.get("headers", {})})
        return responses.pop(0)

    _stream.calls = calls
    return _stream


def test_download_file_fresh(tmp_path, monkeypatch):
    from tream.commands import download as dl

    content = b"hello world"
    monkeypatch.setattr(
        dl.httpx, "stream", _fake_stream_factory([_FakeStreamResponse([content])])
    )
    status, written = dl._download_file(
        _FakeClient(), HASH_A, {"id": 1, "path": "movie.mkv", "length": len(content)}, tmp_path
    )
    assert status == "downloaded"
    assert written == len(content)
    assert (tmp_path / "movie.mkv").read_bytes() == content
    assert not (tmp_path / "movie.mkv.part").exists()


def test_download_file_resumes_partial(tmp_path, monkeypatch):
    from tream.commands import download as dl

    dest = tmp_path / "movie.mkv"
    part = _partial_path(dest)
    part.write_bytes(b"hello ")
    stream = _fake_stream_factory(
        [_FakeStreamResponse([b"world"], status_code=206, headers={"content-length": "5"})]
    )
    monkeypatch.setattr(dl.httpx, "stream", stream)
    status, written = dl._download_file(
        _FakeClient(), HASH_A, {"id": 1, "path": "movie.mkv", "length": 11}, tmp_path
    )
    assert status == "resumed"
    assert written == 5
    assert dest.read_bytes() == b"hello world"
    assert stream.calls[0]["headers"]["Range"] == "bytes=6-"


def test_download_file_restarts_when_range_ignored(tmp_path, monkeypatch):
    from tream.commands import download as dl

    dest = tmp_path / "movie.mkv"
    _partial_path(dest).write_bytes(b"stale")
    full_content = b"fresh-complete!"
    monkeypatch.setattr(
        dl.httpx,
        "stream",
        _fake_stream_factory([_FakeStreamResponse([full_content], status_code=200)]),
    )
    status, written = dl._download_file(
        _FakeClient(), HASH_A, {"id": 1, "path": "movie.mkv", "length": len(full_content)}, tmp_path
    )
    assert status == "downloaded"
    assert written == len(full_content)
    assert dest.read_bytes() == full_content


def test_download_file_skips_complete(tmp_path, monkeypatch):
    from tream.commands import download as dl

    dest = tmp_path / "movie.mkv"
    dest.write_bytes(b"complete")

    def _fail_stream(*args, **kwargs):
        raise AssertionError("should not stream when file is complete")

    monkeypatch.setattr(dl.httpx, "stream", _fail_stream)
    status, written = dl._download_file(
        _FakeClient(), HASH_A, {"id": 1, "path": "movie.mkv", "length": 8}, tmp_path
    )
    assert status == "skipped"
    assert written == 0


def test_download_file_interrupted_keeps_part(tmp_path, monkeypatch):
    from tream.commands import download as dl

    def _explode(*args, **kwargs):
        raise RuntimeError("connection lost")

    monkeypatch.setattr(dl.httpx, "stream", _explode)
    status, _ = dl._download_file(
        _FakeClient(), HASH_A, {"id": 1, "path": "movie.mkv", "length": 100}, tmp_path
    )
    assert status == "failed"
    assert not (tmp_path / "movie.mkv").exists()


# ---------------------------------------------------------------------------
# CLI smoke tests
# ---------------------------------------------------------------------------

def test_cli_version():
    result = _invoke_cli(["--version"])
    assert result.exit_code == 0
    assert "tream" in result.output


def test_cli_help_routing():
    for flag in ("-h", "--help"):
        root = _invoke_cli([flag])
        assert root.exit_code == 0
        assert "--download" in root.output

    config_help = _invoke_cli(["config", "--help"])
    assert config_help.exit_code == 0
    assert "Manage tream configuration" in config_help.output

    get_help = _invoke_cli(["config", "get", "--help"])
    assert get_help.exit_code == 0
    assert "Read a configuration value" in get_help.output


def test_cli_rejects_invalid_pick():
    result = _invoke_cli(["blade runner", "--pick", "0"])
    assert result.exit_code == 1


def test_cli_rejects_unknown_provider():
    result = _invoke_cli(["blade runner", "-P", "notarealprovider"])
    assert result.exit_code == 1
    assert "notarealprovider" in result.output


def test_cli_clear_without_history_flag():
    result = _invoke_cli(["--clear"])
    assert result.exit_code == 1


def test_cli_history_clear(monkeypatch, tmp_path):
    from tream.commands import history as history_mod

    history_file = tmp_path / "history.json"
    history_file.write_text("[]")
    monkeypatch.setattr(history_mod, "get_history_path", lambda: history_file)
    result = _invoke_cli(["-H", "--clear"])
    assert result.exit_code == 0
    assert not history_file.exists()


def test_cli_output_requires_download():
    result = _invoke_cli(["movie", "-o", "/tmp/x"])
    assert result.exit_code == 1


# ---------------------------------------------------------------------------
# Config CLI
# ---------------------------------------------------------------------------

def _run_config(args, monkeypatch, config):
    from tream.commands import config_cmd

    saved: dict = {}
    monkeypatch.setattr(config_cmd, "load_config", lambda: json.loads(json.dumps(config)))
    monkeypatch.setattr(config_cmd, "save_config", lambda data: saved.update(data))
    result = _invoke_cli(args, runner=config_cmd.config_app)
    return result, saved


def test_config_set_rejects_invalid_buffer(monkeypatch):
    result, saved = _run_config(
        ["set", "playback.buffer", "nonsense"], monkeypatch, {"playback": {"buffer": "256M"}}
    )
    assert result.exit_code == 1
    assert saved == {}


def test_config_set_persists_valid_value(monkeypatch):
    result, saved = _run_config(
        ["set", "playback.buffer", "512M"], monkeypatch, {"playback": {"buffer": "256M"}}
    )
    assert result.exit_code == 0
    assert saved["playback"]["buffer"] == "512M"


def test_config_set_rejects_unknown_provider(monkeypatch):
    result, saved = _run_config(
        ["set", "search.providers", "[yts, bogus]"], monkeypatch, {"search": {"providers": ["yts"]}}
    )
    assert result.exit_code == 1
    assert saved == {}


def test_config_get_prints_value(monkeypatch):
    result, _ = _run_config(["get", "general.player"], monkeypatch, {"general": {"player": "mpv"}})
    assert result.exit_code == 0
    assert "mpv" in result.output


def test_config_validate_flags_bad_provider(monkeypatch, tmp_path):
    from tream.commands import config_cmd

    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text('[search]\nproviders = ["yts", "bogus"]\n')
    monkeypatch.setattr(config_cmd, "get_config_path", lambda: cfg_file)
    result = _invoke_cli(["validate"], runner=config_cmd.config_app)
    assert result.exit_code == 1
    assert "bogus" in result.output


def test_config_set_rejects_non_bool_prewarm(monkeypatch):
    result, saved = _run_config(
        ["set", "playback.prewarm", "nonsense"], monkeypatch, {"playback": {}}
    )
    assert result.exit_code == 1
    assert saved == {}


# ---------------------------------------------------------------------------
# Playback session loop (post-playback menu)
# ---------------------------------------------------------------------------

class _FakeRuntime:
    def __init__(self, *args, **kwargs):
        self.player_binary = "mpv"
        self.buf_bytes = 1024
        self.port = 8090
        self.error = ""
        self.last_loaded_infohash = ""

    def start(self):
        return True

    def client(self):
        return _FakeTSClient()

    def stop(self):
        return None


class _FakeTSClient:
    def __init__(self):
        self.added = []
        self.dropped = []
        self.files = [{"id": 1, "path": "movie.mkv", "length": 100}]

    def configure_settings(self, **kwargs):
        return True

    def add_torrent(self, link, title=""):
        self.added.append(link)
        return {}

    def wait_for_files(self, infohash, timeout=35.0):
        return self.files

    def get_stream_url(self, infohash, file_id=None, filename=""):
        return "http://127.0.0.1:8090/stream/fake"

    def drop_torrent(self, infohash):
        self.dropped.append(infohash)


def _base_cfg():
    return {"general": {}, "playback": {}, "series": {}, "subtitles": {}}


def test_watch_stream_reuses_results_after_back(monkeypatch):
    from tream.commands import watch as w

    searches: list[str] = []

    async def fake_search(query, cfg, providers_override=None, min_seeders=None):
        searches.append(query)
        return [_result("a", 5), _result("b", 3)]

    monkeypatch.setattr(w, "WatchRuntime", _FakeRuntime)
    monkeypatch.setattr(w, "load_config", _base_cfg)
    monkeypatch.setattr(w, "search_all", fake_search)
    monkeypatch.setattr(w, "interactive_pick_result", lambda q, r, page_size=10: r[0])
    actions = iter([w.ACTION_BACK, w.ACTION_QUIT])
    monkeypatch.setattr(w, "_play_torrent_session", lambda *a, **k: next(actions))

    rc = w.watch_stream("blade runner")
    assert rc == 0
    assert searches == ["blade runner"]  # "back to results" must not re-search


def test_watch_stream_new_search_prompts_and_researches(monkeypatch):
    from tream.commands import watch as w

    searches: list[str] = []

    async def fake_search(query, cfg, providers_override=None, min_seeders=None):
        searches.append(query)
        return [_result("a", 5)]

    monkeypatch.setattr(w, "WatchRuntime", _FakeRuntime)
    monkeypatch.setattr(w, "load_config", _base_cfg)
    monkeypatch.setattr(w, "search_all", fake_search)
    monkeypatch.setattr(w, "interactive_pick_result", lambda q, r, page_size=10: r[0])
    monkeypatch.setattr(w, "_prompt_query_again", lambda prev: "dune")
    actions = iter([w.ACTION_NEW_SEARCH, w.ACTION_QUIT])
    monkeypatch.setattr(w, "_play_torrent_session", lambda *a, **k: next(actions))

    rc = w.watch_stream("first")
    assert rc == 0
    assert searches == ["first", "dune"]


def test_play_torrent_session_drops_previous_torrent(monkeypatch):
    from tream.commands import history as history_mod
    from tream.commands import watch as w

    class _FakeRunner:
        def __init__(self, **kwargs):
            pass

        def play(self, stream_url, is_playlist=False):
            return 0.0

    fake_client = _FakeTSClient()

    class _Runtime(_FakeRuntime):
        def client(self):
            return fake_client

    monkeypatch.setattr(w, "PlayerRunner", _FakeRunner)
    monkeypatch.setattr(w, "_fetch_subtitles_safe", lambda *a, **k: None)
    monkeypatch.setattr(history_mod, "add_history_entry", lambda **k: None)

    runtime = _Runtime()
    runtime.last_loaded_infohash = HASH_B
    action = w._play_torrent_session(
        runtime,
        f"magnet:?xt=urn:btih:{HASH_A}",
        "Movie",
        HASH_A,
        _base_cfg(),
        is_series=False,
        resume_seconds=0.0,
        forced_season=None,
        forced_episode=None,
        verbose=False,
        once=True,
        allow_result_loop=True,
    )
    assert action == w.ACTION_DONE
    assert fake_client.dropped == [HASH_B]
    assert runtime.last_loaded_infohash == HASH_A


def test_play_series_session_next_episode(monkeypatch, tmp_path):
    import sys as _sys

    from tream.commands import history as history_mod
    from tream.commands import watch as w
    from tream.core.series import EpisodeInfo

    class _TTY:
        def isatty(self):
            return True

    ep1 = EpisodeInfo(file_id=1, path="S01E01.mkv", season=1, episode=1, size=0, title="e1")
    ep2 = EpisodeInfo(file_id=2, path="S01E02.mkv", season=1, episode=2, size=0, title="e2")
    seasons = {1: [ep1, ep2]}

    played: list[str] = []
    builds: list[int] = []
    starts: list[int] = []
    saved: list[dict] = []

    class _FakeRunner:
        def __init__(self, **kwargs):
            self.last_playlist_pos = None
            starts.append(kwargs.get("playlist_start", 0))

        def play(self, stream_url, is_playlist=False):
            played.append(str(stream_url))
            return 100.0

    def fake_build(episodes, start_index, base_stream_url_getter):
        builds.append(start_index)
        path = tmp_path / f"playlist_{start_index}.m3u"
        path.write_text("#EXTM3U\n")
        return path

    menus = iter([(w.ACTION_NEXT, ep2), (w.ACTION_QUIT, None)])

    monkeypatch.setattr(_sys, "stdin", _TTY())
    monkeypatch.setattr(w, "PlayerRunner", _FakeRunner)
    monkeypatch.setattr(w, "build_season_playlist", fake_build)
    monkeypatch.setattr(w, "_fetch_subtitles_safe", lambda *a, **k: None)
    monkeypatch.setattr(w, "_start_prewarm", lambda *a, **k: None)
    monkeypatch.setattr(w, "_select_episode", lambda *a, **k: ep1)
    monkeypatch.setattr(w, "_post_play_menu", lambda *a, **k: next(menus))
    monkeypatch.setattr(w, "get_resume_position", lambda ih: None)
    monkeypatch.setattr(w, "get_resume_by_title", lambda t: None)
    monkeypatch.setattr(w, "save_resume_position", lambda **kw: saved.append(kw))
    monkeypatch.setattr(history_mod, "add_history_entry", lambda **k: None)

    action = w._play_series_session(
        _FakeRuntime(),
        _FakeTSClient(),
        seasons,
        "magnet:?xt=urn:btih:" + HASH_A,
        "Show",
        HASH_A,
        _base_cfg(),
        0.0,
        1,
        1,
        False,
        False,
        True,
    )
    assert action == w.ACTION_QUIT
    assert builds == [0, 0]  # full season playlist built each time
    assert starts == [0, 1]  # MPV starts at E01 then E02 so 'p' works
    assert [Path(p).name for p in played] == ["playlist_0.m3u", "playlist_0.m3u"]
    assert [(s["season"], s["episode"]) for s in saved] == [(1, 1), (1, 2)]
    # Playlists must be cleaned up
    assert not list(tmp_path.glob("playlist_*.m3u"))


def test_play_series_session_tracks_auto_advanced_episode(monkeypatch, tmp_path):
    from tream.commands import history as history_mod
    from tream.commands import watch as w
    from tream.core.series import EpisodeInfo

    class _TTY:
        def isatty(self):
            return True

    eps = [
        EpisodeInfo(file_id=i, path=f"S01E0{i}.mkv", season=1, episode=i, size=0, title=f"e{i}")
        for i in (1, 2, 3)
    ]
    seasons = {1: eps}
    saved: list[dict] = []
    menu_calls: list[dict] = []

    class _FakeRunner:
        def __init__(self, **kwargs):
            # MPV auto-advanced one episode from the selected one
            self.last_playlist_pos = 1

        def play(self, stream_url, is_playlist=False):
            return 42.0

    def fake_menu(title, final_pos, next_ep, allow_result_loop, current_ep=None, allow_episode_pick=False):
        menu_calls.append({"current_ep": current_ep, "next_ep": next_ep, "final_pos": final_pos})
        return w.ACTION_QUIT, None

    monkeypatch.setattr(w.sys, "stdin", _TTY())
    monkeypatch.setattr(w, "PlayerRunner", _FakeRunner)
    monkeypatch.setattr(
        w, "build_season_playlist", lambda *a, **k: tmp_path / "pl.m3u"
    )
    monkeypatch.setattr(w, "_fetch_subtitles_safe", lambda *a, **k: None)
    monkeypatch.setattr(w, "_start_prewarm", lambda *a, **k: None)
    monkeypatch.setattr(w, "_select_episode", lambda *a, **k: eps[0])
    monkeypatch.setattr(w, "_post_play_menu", fake_menu)
    monkeypatch.setattr(w, "get_resume_position", lambda ih: None)
    monkeypatch.setattr(w, "save_resume_position", lambda **kw: saved.append(kw))
    monkeypatch.setattr(history_mod, "add_history_entry", lambda **k: None)

    action = w._play_series_session(
        _FakeRuntime(),
        _FakeTSClient(),
        seasons,
        "magnet:?xt=urn:btih:" + HASH_A,
        "Show",
        HASH_A,
        _base_cfg(),
        0.0,
        1,
        1,
        False,
        False,
        True,
    )
    assert action == w.ACTION_QUIT
    # Resume/history must point at the episode that actually ended (E02)
    assert [(s["season"], s["episode"], s["timestamp"]) for s in saved] == [(1, 2, 42.0)]
    assert menu_calls and menu_calls[0]["current_ep"] is eps[1]
    assert menu_calls[0]["next_ep"] is eps[2]


# ---------------------------------------------------------------------------
# Live terminal controls during playback
# ---------------------------------------------------------------------------

def test_terminal_key_command_mapping():
    from tream.core.player import terminal_key_command

    assert terminal_key_command("n") == ["playlist-next", "force"]
    assert terminal_key_command("N") == ["playlist-next", "force"]
    assert terminal_key_command("p") == ["playlist-prev", "force"]
    assert terminal_key_command("q") == ["quit"]
    assert terminal_key_command(" ") == ["cycle", "pause"]
    assert terminal_key_command("\x1b[C") == ["seek", "5"]  # right arrow
    assert terminal_key_command("\x1b[D") == ["seek", "-5"]  # left arrow
    assert terminal_key_command("\x1b[A") == ["seek", "60"]  # up arrow
    assert terminal_key_command("\x1b[B") == ["seek", "-60"]  # down arrow
    assert terminal_key_command("x") is None
    assert terminal_key_command("") is None


def test_mpv_send_command_without_server_returns_false():
    from tream.core.player import MPVIPCClient

    client = MPVIPCClient("/tmp/tream-definitely-not-running.sock")
    assert client.send_command("quit") is False


# ---------------------------------------------------------------------------
# Start-up latency helpers
# ---------------------------------------------------------------------------

def test_wait_for_files_checks_immediately(monkeypatch):
    from tream.core import torrserver as ts

    client = ts.TorrServerClient()
    monkeypatch.setattr(client, "get_torrent", lambda ih: {"file_stats": [{"id": 1}]})
    sleep_calls: list[float] = []
    monkeypatch.setattr(ts.time, "sleep", lambda s: sleep_calls.append(s))

    files = client.wait_for_files("abc", timeout=5.0)
    assert files == [{"id": 1}]
    assert sleep_calls == []  # metadata ready on the first check -> no sleeping


def test_prewarm_stream_swallows_errors(monkeypatch):
    from tream.commands import watch as w

    def _explode(*args, **kwargs):
        raise RuntimeError("connection refused")

    monkeypatch.setattr(w.httpx, "stream", _explode)
    w._prewarm_stream("http://127.0.0.1:1/stream")  # must not raise


def test_prewarm_stream_reads_at_most_one_chunk(monkeypatch):
    from tream.commands import watch as w

    chunks: list[int] = []

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def raise_for_status(self):
            return None

        def iter_bytes(self, chunk_size=65536):
            chunks.append(chunk_size)
            yield b"x" * 1024

    monkeypatch.setattr(w.httpx, "stream", lambda *a, **k: _Resp())
    w._prewarm_stream("http://127.0.0.1:8090/stream/fake")
    assert chunks == [65536]  # stops after the first chunk


def test_select_episode_forced_values(monkeypatch):
    from tream.commands import watch as w
    from tream.core.series import EpisodeInfo

    ep1 = EpisodeInfo(file_id=1, path="S01E01.mkv", season=1, episode=1, size=0, title="a")
    ep2 = EpisodeInfo(file_id=2, path="S02E05.mkv", season=2, episode=5, size=0, title="b")
    seasons = {1: [ep1], 2: [ep2]}

    monkeypatch.setattr(w, "get_resume_position", lambda ih: None)
    assert w._select_episode(seasons, 2, 5, HASH_A) is ep2
    assert w._select_episode(seasons, None, 5, HASH_A) is ep2
    assert w._select_episode(seasons, 3, 1, HASH_A) is None
    assert w._select_episode(seasons, 1, None, HASH_A) is ep1  # single episode auto-selects


def test_pick_prewarm_episode_prefers_resume_target():
    from tream.commands import watch as w
    from tream.core.series import EpisodeInfo

    ep1 = EpisodeInfo(file_id=1, path="S01E01.mkv", season=1, episode=1, size=0, title="a")
    ep2 = EpisodeInfo(file_id=2, path="S02E05.mkv", season=2, episode=5, size=0, title="b")
    seasons = {1: [ep1], 2: [ep2]}

    # No resume state -> first episode
    assert w._pick_prewarm_episode(seasons, None) is ep1
    assert w._pick_prewarm_episode(seasons, {}) is ep1
    # Forced season/episode overrides resume state
    assert w._pick_prewarm_episode(seasons, {"season": 1, "episode": 1}, forced_season=2, forced_episode=5) is ep2
    assert w._pick_prewarm_episode(seasons, None, forced_season=2) is ep2
    # Resume state matching an episode -> that episode
    assert w._pick_prewarm_episode(seasons, {"season": 2, "episode": 5}) is ep2
    # Resume state without season -> search all seasons
    assert w._pick_prewarm_episode(seasons, {"episode": 5}) is ep2
    # Unknown/garbage resume state -> fall back to first episode
    assert w._pick_prewarm_episode(seasons, {"season": 9, "episode": 9}) is ep1
    assert w._pick_prewarm_episode(seasons, {"season": "x", "episode": "y"}) is ep1


def test_mpv_does_not_set_giant_stream_buffer_size(monkeypatch):
    from tream.core import player as p

    captured_cmd: list[str] = []

    class _FakeProc:
        def wait(self):
            return 0

    def fake_popen(cmd, **kwargs):
        captured_cmd.extend(cmd)
        return _FakeProc()

    monkeypatch.setattr(p.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(p.MPVIPCClient, "get_time_pos", lambda self: None)
    monkeypatch.setattr(p.MPVIPCClient, "get_playlist_pos", lambda self: None)
    monkeypatch.setattr(p.sys, "stdin", type("_NoTTY", (), {"isatty": lambda self: False})())

    runner = p.PlayerRunner(player_binary="mpv", buffer_bytes=256 * 1024 * 1024, title="Test")
    runner.play("http://127.0.0.1:8090/stream/movie.mkv")

    assert any(arg.startswith("--demuxer-max-bytes=") for arg in captured_cmd)
    assert "--cache-pause-initial=no" in captured_cmd
    assert "--cache-pause-wait=6" in captured_cmd
    assert not any(arg.startswith("--stream-buffer-size=") for arg in captured_cmd)


def test_torrserver_configure_settings_defaults_and_client_reuse(monkeypatch):
    from tream.core import torrserver as ts

    posted: list[dict] = []

    class _Resp:
        status_code = 200
        text = "ok"

        def __init__(self, data):
            self._data = data

        def json(self):
            return self._data

    class _FakeHTTPClient:
        is_closed = False

        def post(self, url, json=None, **kwargs):
            posted.append({"url": url, "json": json})
            if isinstance(json, dict) and json.get("action") == "get":
                return _Resp({"RetrackersMode": 0, "DefaultTrackers": "", "EnableLPD": False, "CacheSize": 67108864})
            return _Resp({})

        def close(self):
            self.is_closed = True

    fake_http = _FakeHTTPClient()
    monkeypatch.setattr(ts.httpx, "Client", lambda **kwargs: fake_http)

    client = ts.TorrServerClient(port=8090)
    assert client.configure_settings(buffer_bytes=128 * 1024 * 1024) is True
    client.get_torrent(HASH_A)
    client.close()

    assert posted[0]["json"]["action"] == "get"
    sets = posted[1]["json"]["sets"]
    assert sets["PreloadCache"] == 0
    assert sets["ResponsiveMode"] is True
    assert sets["CacheSize"] == 128 * 1024 * 1024
    assert sets["RetrackersMode"] == 1  # healed when zeroed by older tream release
    assert sets["DefaultTrackers"]
    assert sets["EnableLPD"] is True
    assert len(posted) == 3
    assert fake_http.is_closed is True


def test_config_preload_cache_zero_and_responsive_mode(monkeypatch):
    result, saved = _run_config(
        ["set", "playback.preload_cache", "0"], monkeypatch, {"playback": {"preload_cache": 10}}
    )
    assert result.exit_code == 0
    assert saved["playback"]["preload_cache"] == 0

    bad, saved_bad = _run_config(
        ["set", "playback.preload_cache", "101"], monkeypatch, {"playback": {}}
    )
    assert bad.exit_code == 1
    assert saved_bad == {}

    resp_res, saved_resp = _run_config(
        ["set", "playback.responsive_mode", "false"], monkeypatch, {"playback": {}}
    )
    assert resp_res.exit_code == 0
    assert saved_resp["playback"]["responsive_mode"] is False


def test_play_movie_session_prewarms_on_fresh_start(monkeypatch):
    from tream.commands import history as history_mod
    from tream.commands import watch as w

    prewarmed: list[str] = []

    class _FakeRunner:
        def __init__(self, **kwargs):
            pass

        def play(self, stream_url, is_playlist=False):
            return 0.0

    class _ImmediateThread:
        def __init__(self, target=None, args=(), daemon=None):
            self._target = target
            self._args = args

        def start(self):
            if self._target:
                self._target(*self._args)

    monkeypatch.setattr(w, "PlayerRunner", _FakeRunner)
    monkeypatch.setattr(w, "_fetch_subtitles_safe", lambda *a, **k: None)
    monkeypatch.setattr(w, "_prewarm_stream", lambda url: prewarmed.append(url))
    monkeypatch.setattr(w.threading, "Thread", _ImmediateThread)
    monkeypatch.setattr(history_mod, "add_history_entry", lambda **k: None)

    action = w._play_movie_session(
        _FakeRuntime(),
        _FakeTSClient(),
        [{"id": 1, "path": "movie.mkv", "length": 1000}],
        f"magnet:?xt=urn:btih:{HASH_A}",
        "Movie",
        HASH_A,
        _base_cfg(),
        resume_seconds=0.0,
        verbose=False,
        once=True,
        allow_result_loop=False,
    )
    assert action == w.ACTION_DONE
    assert prewarmed == []  # async-subtitle MPV launches directly without duplicate byte-0 GET

    vlc_rt = _FakeRuntime()
    vlc_rt.player_binary = "vlc"

    action_vlc = w._play_movie_session(
        vlc_rt,
        _FakeTSClient(),
        [{"id": 1, "path": "movie.mkv", "length": 1000}],
        f"magnet:?xt=urn:btih:{HASH_A}",
        "Movie",
        HASH_A,
        _base_cfg(),
        resume_seconds=0.0,
        verbose=False,
        once=True,
        allow_result_loop=False,
    )
    assert action_vlc == w.ACTION_DONE
    assert prewarmed == ["http://127.0.0.1:8090/stream/fake"]


def test_termux_open_url_unwraps_m3u_playlist(tmp_path, monkeypatch):
    from tream.core import player as p

    playlist = tmp_path / "season.m3u"
    playlist.write_text("#EXTM3U\n#EXTINF:-1,Ep 1\nhttp://127.0.0.1:8090/stream/ep1.mkv\n", encoding="utf-8")

    launched: list[list[str]] = []

    class _FakeProc:
        def wait(self):
            return 0

    def fake_popen(cmd, **kwargs):
        launched.append(cmd)
        return _FakeProc()

    monkeypatch.setattr(p.subprocess, "Popen", fake_popen)

    runner = p.PlayerRunner(player_binary="termux-open-url", buffer_bytes=1024, title="Show")
    runner.play(str(playlist), is_playlist=True)

    assert launched == [["termux-open-url", "http://127.0.0.1:8090/stream/ep1.mkv"]]


def test_termux_detect_and_launch_android_mpv_with_vlc_fallback(tmp_path, monkeypatch):
    from tream.core import player as p

    monkeypatch.setattr(p, "is_termux", lambda: True)
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setattr(p.shutil, "which", lambda name: f"/system/bin/{name}" if name in ("am", "termux-open-url") else None)

    assert p.detect_player("mpv") == "android:mpv"
    assert p.detect_player("vlc") == "android:vlc"

    calls: list[list[str]] = []

    class _Res:
        def __init__(self, rc, stderr=""):
            self.returncode = rc
            self.stdout = ""
            self.stderr = stderr

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        if "is.xyz.mpv/.MPVActivity" in cmd:
            return _Res(0, "Error: Activity class {is.xyz.mpv/is.xyz.mpv.MPVActivity} does not exist.")
        return _Res(0, "")

    monkeypatch.setattr(p.subprocess, "run", fake_run)

    playlist = tmp_path / "season.m3u"
    playlist.write_text("#EXTM3U\nhttp://127.0.0.1:8090/stream/ep1.mkv\n", encoding="utf-8")

    runner = p.PlayerRunner(player_binary="android:mpv", buffer_bytes=1024, title="Show")
    runner.play(str(playlist), is_playlist=True)

    assert len(calls) == 2
    assert "is.xyz.mpv/.MPVActivity" in calls[0]
    assert "http://127.0.0.1:8090/stream/ep1.mkv" in calls[0]
    assert "org.videolan.vlc/org.videolan.vlc.gui.video.VideoPlayerActivity" in calls[1]


def test_audio_sub_extraction_and_picker_metadata_layout():
    from tream.providers.base import extract_audio_sub
    from tream.utils.picker import _format_result_detail, _format_result_label

    assert extract_audio_sub("Lord of Mysteries S01E09 1080p WEB-DL DUAL H264") == "DUAL"
    assert extract_audio_sub("[Judas] Jujutsu Kaisen [Dual-Audio][Multi-Subs]") == "DUAL"
    assert extract_audio_sub("Solo Leveling S01E01 English Dub 1080p") == "DUB"
    assert extract_audio_sub("[SubsPlease] Frieren - 28 (1080p)") == "SUB"
    assert extract_audio_sub("Some Anime - 01", category="Anime - English-translated") == "SUB"
    assert extract_audio_sub("Some Anime - 01", category="Anime - Raw") == "RAW"
    assert extract_audio_sub("Yellow Submarine (1968) [1080p]") == ""

    r = SearchResult(
        title="Lord of Mysteries S01E09 Party REPACK 1080p CR WEB-DL DUAL DDP2 0 H 264-Kitsune",
        magnet=f"magnet:?xt=urn:btih:{HASH_A}",
        infohash=HASH_A,
        size=1_400_000_000,
        seeders=80,
        leechers=4,
        provider="apibay",
        quality="1080P",
        category="TV",
    )
    label = _format_result_label(r, 1)
    assert label.startswith(" 1. [1.3 GB | S:80 L:4] [1080P] [DUAL] [apibay] Lord of Mysteries")
    detail = _format_result_detail(r)
    assert "H 264-Kitsune" in detail
    assert "S:80 L:4" in detail
    assert "DUAL" in detail


def test_ui_markup_table_and_progress():
    from tream.utils.ui import ProgressBar, Table, _clip_line, render_markup

    assert render_markup("[bold cyan]tream[/bold cyan] [dim]v1[/dim]", color=False) == "tream v1"
    assert "\x1b[1;36m" in render_markup("[bold cyan]tream[/bold cyan]", color=True)
    assert _clip_line("hello\nworld", 20) == "hello world"
    assert _clip_line("abcdefghij", 6) == "abcde…"

    table = Table(title="tream :: test")
    table.add_column("#", justify="right")
    table.add_column("Title", max_width=20)
    table.add_row("1", "Blade Runner 2049")
    rendered = table.render(term_width=80, color=False)
    assert "tream :: test" in rendered
    assert "Blade Runner 2049" in rendered

    buf = io.StringIO()
    with ProgressBar("downloading movie.mkv", total=100, completed=50, stream=buf) as pb:
        pb.update(completed=100)
    assert "100%" in buf.getvalue()


def test_update_detects_uv_tool_env(monkeypatch):
    from tream.commands import update as upd

    ran: list[list[str]] = []

    class _Res:
        returncode = 0
        stdout = ""
        stderr = ""

    monkeypatch.setattr(upd, "_detect_git_repo", lambda: None)
    monkeypatch.setattr(upd.sys, "prefix", "/home/user/.local/share/uv/tools/tream")
    monkeypatch.setattr(upd.sys, "executable", "/home/user/.local/share/uv/tools/tream/bin/python")
    monkeypatch.setattr(upd.subprocess, "run", lambda cmd, **kw: ran.append(cmd) or _Res())

    assert upd.run_update() == 0
    assert ran == [["uv", "tool", "upgrade", "tream"]]


def test_start_prewarm_skips_blind_guess_on_multi_episode_pack(monkeypatch):
    from tream.commands import watch as w
    from tream.core.series import EpisodeInfo

    ep1 = EpisodeInfo(file_id=1, path="S01E01.mkv", season=1, episode=1, size=0, title="a")
    ep2 = EpisodeInfo(file_id=2, path="S01E02.mkv", season=1, episode=2, size=0, title="b")
    seasons = {1: [ep1, ep2]}
    started: list[tuple] = []

    class _FakeThread:
        def __init__(self, target=None, args=(), daemon=None):
            started.append(args)

        def start(self):
            pass

    monkeypatch.setattr(w.threading, "Thread", _FakeThread)
    client = _FakeTSClient()

    # Multi-episode without resume or --episode: do NOT prewarm Ep 1 blindly
    w._start_prewarm(client, HASH_A, seasons, {"playback": {"prewarm": True}}, resume_state=None)
    assert started == []

    # With resume or --episode: DO prewarm the known target
    w._start_prewarm(
        client,
        HASH_A,
        seasons,
        {"playback": {"prewarm": True}},
        resume_state={"season": 1, "episode": 2},
    )
    assert len(started) == 1


def test_subtitle_query_cleaning_and_rest_download(tmp_path, monkeypatch):
    import gzip
    from tream.utils import subtitles as subs

    q, s, e = subs.clean_subtitle_query(
        "[VARYG] Rascal Does Not Dream of Bunny Girl Senpai S01E02 1080p CR WEB-DL DUAL"
    )
    assert q == "Rascal Does Not Dream of Bunny Girl Senpai"
    assert (s, e) == (1, 2)

    raw_ass = b"[Script Info]\nTitle: English\n"
    gz_ass = gzip.compress(raw_ass)

    class _FakeResp:
        def __init__(self, status_code, json_data=None, content=b""):
            self.status_code = status_code
            self._json = json_data
            self.content = content

        def json(self):
            return self._json

    class _FakeClient:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, **kwargs):
            if "rest.opensubtitles.org" in url:
                return _FakeResp(
                    200,
                    json_data=[
                        {
                            "IDSubtitleFile": "999",
                            "SubFormat": "ssa",
                            "SubDownloadsCnt": "500",
                            "SubDownloadLink": "https://dl.opensubtitles.org/file/999.gz",
                        }
                    ],
                )
            return _FakeResp(200, content=gz_ass)

    monkeypatch.setattr(subs.httpx, "Client", _FakeClient)
    monkeypatch.setattr(subs.tempfile, "gettempdir", lambda: str(tmp_path))

    out = subs.fetch_subtitles(
        "Rascal Does Not Dream of Bunny Girl Senpai S01E02 1080p",
        config={"subtitles": {"enabled": True, "languages": ["en"]}},
    )
    assert out is not None
    assert out.suffix == ".ass"
    assert out.read_bytes() == raw_ass


def test_find_torrent_subtitle_matches_episode_and_movie():
    from tream.commands.watch import _find_torrent_subtitle

    files = [
        {"id": 1, "path": "Show/S01E01.mkv", "length": 1000},
        {"id": 2, "path": "Show/S01E02.mkv", "length": 1000},
        {"id": 3, "path": "Show/S01E01.en.srt", "length": 50},
        {"id": 4, "path": "Show/S01E02.en.ass", "length": 60},
    ]
    matched = _find_torrent_subtitle(
        files,
        "Show/S01E02.mkv",
        {"subtitles": {"languages": ["en"]}},
        season=1,
        episode=2,
    )
    assert matched is not None
    assert matched["id"] == 4


def test_subtitles_enabled_by_default(monkeypatch):
    import tomllib
    from tream.commands import doctor as doc
    from tream.core.config import get_default_config_content
    from tream.utils import subtitles as subs

    default_cfg = tomllib.loads(get_default_config_content())
    assert default_cfg["subtitles"]["enabled"] is True

    called: list[str] = []
    monkeypatch.setattr(
        subs,
        "_fetch_from_opensubtitles_rest",
        lambda title, lang, s, e, logger: called.append(title) or None,
    )

    subs.fetch_subtitles("Inception 2010", config={})
    assert called == ["Inception 2010"]

    status, msg, _ = doc._check_subtitles({})
    assert status == "ok"
    assert "subtitles enabled" in msg


def test_picker_sort_label_and_preference_persistence(tmp_path, monkeypatch):
    import sys as _sys
    from tream.core import config as cfg_mod
    from tream.providers.base import SearchResult
    from tream.utils import picker, ui

    assert picker.SORT_MODES["stable"] == "Most stable"

    class _TTY:
        def isatty(self):
            return True

    monkeypatch.setattr(_sys, "stdin", _TTY())
    monkeypatch.setattr(cfg_mod, "get_config_path", lambda: tmp_path / "config.toml")

    r_sub_720 = SearchResult(
        title="Show S01 720p SUB",
        magnet=f"magnet:?xt=urn:btih:{HASH_A}",
        infohash=HASH_A,
        size=1 * 1024**3,
        seeders=50,
        leechers=2,
        provider="nyaa",
        quality="720P",
        category="Anime",
    )
    r_dub_1080 = SearchResult(
        title="Show S01 1080p DUB",
        magnet=f"magnet:?xt=urn:btih:{HASH_B}",
        infohash=HASH_B,
        size=2 * 1024**3,
        seeders=100,
        leechers=5,
        provider="apibay",
        quality="1080P",
        category="Anime",
    )
    results = [r_sub_720, r_dub_1080]

    # Run 1: user changes sort -> stable, sub/dub -> SUB, resolution -> 720P, then cancels
    actions = iter(["__SORT__", "stable", "__FILTER_AUDIO__", "SUB", "__FILTER_QUALITY__", "720P", None])
    monkeypatch.setattr(ui, "select", lambda prompt, choices, **kw: next(actions))

    assert picker.interactive_pick_result("show", results) is None

    # Saved to config.toml without leaving garbage
    saved = cfg_mod.load_config()["search"]
    assert saved["sort"] == "stable"
    assert saved["audio_filter"] == "SUB"
    assert saved["resolution_filter"] == "720P"

    # Run 2: new picker starts with saved preferences already applied
    seen_choices: list[list[object]] = []

    def inspect_select(prompt, choices, **kw):
        seen_choices.append([c.value for c in choices])
        return None

    monkeypatch.setattr(ui, "select", inspect_select)
    picker.interactive_pick_result("show", results)
    assert r_sub_720 in seen_choices[0]
    assert r_dub_1080 not in seen_choices[0]


def test_lazy_torrserver_startup_on_empty_or_cancel(monkeypatch):
    from tream.commands import watch as w

    started: list[bool] = []

    class _TrackingRuntime(_FakeRuntime):
        def start(self):
            started.append(True)
            return True

    async def empty_search(query, cfg, providers_override=None, min_seeders=None):
        return []

    monkeypatch.setattr(w, "WatchRuntime", _TrackingRuntime)
    monkeypatch.setattr(w, "load_config", _base_cfg)
    monkeypatch.setattr(w, "search_all", empty_search)

    assert w.watch_stream("nothing") == 1
    assert started == []  # empty search never starts TorrServer

    async def some_search(query, cfg, providers_override=None, min_seeders=None):
        return [_result("item", 10)]

    monkeypatch.setattr(w, "search_all", some_search)
    monkeypatch.setattr(w, "interactive_pick_result", lambda *a, **k: None)
    assert w.watch_stream("cancelled") == 0
    assert started == []  # user cancelling picker never starts TorrServer


def test_ui_live_filter_and_number_quick_pick(monkeypatch):
    from tream.utils import ui

    choices = [ui.Choice("Alpha 720p", "a"), ui.Choice("Beta 1080p", "b"), ui.Choice("Gamma 4K", "c")]
    keys = iter(["/", "1", "0", "8", "0", "ENTER"])
    monkeypatch.setattr(ui, "_read_ui_key", lambda resize_fd=None: next(keys))
    assert ui.select("Pick:", choices) == "b"

    keys2 = iter(["3"])
    monkeypatch.setattr(ui, "_read_ui_key", lambda resize_fd=None: next(keys2))
    assert ui.select("Pick:", choices) == "c"


def test_continue_flag_and_anime_flag_and_filter_flags(monkeypatch, tmp_path):
    from tream.commands import history as h
    from tream.providers.base import SearchResult
    from tream.utils.picker import filter_results_by_flags

    hist_file = tmp_path / "history.json"
    hist_file.write_text(
        json.dumps([{"title": "Show", "magnet": "m", "infohash": HASH_A, "position": 120.0}]),
        encoding="utf-8",
    )
    monkeypatch.setattr(h, "get_history_path", lambda: hist_file)

    resumed: list[str] = []
    from tream.commands import watch as w

    monkeypatch.setattr(w, "resume_from_history", lambda entry, **kw: resumed.append(entry["infohash"]) or 0)
    assert _invoke_cli(["-c"]).exit_code == 0
    assert resumed == [HASH_A]

    captured: dict = {}
    monkeypatch.setattr(w, "watch_stream", lambda **kw: captured.update(kw) or 0)
    assert _invoke_cli(["frieren", "--anime", "--sub", "-q", "1080p"]).exit_code == 0
    assert captured["is_series"] is True
    assert captured["providers"] == ["nyaa"]
    assert captured["audio"] == "SUB"
    assert captured["quality"] == "1080p"

    r1 = SearchResult("Anime 1080p SUB", f"magnet:?xt=urn:btih:{HASH_A}", HASH_A, 1000, 50, 1, "nyaa", "1080P", "Anime")
    r2 = SearchResult("Anime 720p DUB", f"magnet:?xt=urn:btih:{HASH_B}", HASH_B, 1000, 90, 1, "nyaa", "720P", "Anime")
    assert filter_results_by_flags([r1, r2], quality="1080p", audio="SUB") == [r1]


def test_torrserver_setup_asset_and_season_resume(monkeypatch, tmp_path):
    from tream.core import series as ser
    from tream.core import torrserver as ts

    monkeypatch.setattr(ts.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(ts, "is_termux", lambda: False)
    monkeypatch.setattr(ts.sys, "platform", "linux")
    assert ts.get_torrserver_asset_name() == "TorrServer-linux-amd64"

    monkeypatch.setattr(ser, "get_resume_path", lambda: tmp_path / "resume.json")
    ser.save_resume_position(HASH_A, season=1, episode=3, file_id=3, timestamp=500.0, title="Frieren S01E03 1080p", duration=1400.0)
    by_title = ser.get_resume_by_title("[SubsPlease] Frieren - 04 (1080p)")
    assert by_title is not None
    assert by_title["episode"] == 3


def test_provider_failure_tracking_and_alias_and_quick_pick(monkeypatch):
    import asyncio
    from tream.core import search as search_mod
    from tream.providers.base import SearchProvider, SearchResult
    from tream.utils import picker, ui

    class _SilentFailProvider(SearchProvider):
        name = "nyaa"

        async def search(self, query: str) -> list[SearchResult]:
            self.last_error = "ReadTimeout"
            return []

    monkeypatch.setattr(search_mod, "get_enabled_providers", lambda cfg, providers_override=None: [_SilentFailProvider()])
    asyncio.run(search_mod.search_all("frieren", {"search": {}}))
    assert search_mod.get_last_failed_providers() == ["nyaa"]

    r720 = SearchResult("Movie 720p", f"magnet:?xt=urn:btih:{HASH_A}", HASH_A, 1000, 10, 1, "yts", "720P", "Movies")
    r1080 = SearchResult("Movie 1080p", f"magnet:?xt=urn:btih:{HASH_B}", HASH_B, 2000, 20, 1, "yts", "1080P", "Movies")
    assert picker.filter_results_by_flags([r720, r1080], quality="hd") == [r720]
    assert picker.filter_results_by_flags([r720, r1080], quality="fhd") == [r1080]

    # Pressing '2' must ignore control rows with quick_pick=False and not accidentally cancel
    choices = [ui.Choice("Item 1", "item1"), ui.Choice("Cancel", None, quick_pick=False)]
    keys = iter(["2", "1"])
    monkeypatch.setattr(ui, "_read_ui_key", lambda resize_fd=None: next(keys))
    assert ui.select("Pick:", choices) == "item1"


def test_resume_from_history_forwards_series_and_single_file_next(monkeypatch):
    from tream.commands import watch as w

    calls: list[dict] = []

    class _TTY:
        def isatty(self):
            return True

    monkeypatch.setattr(w.sys, "stdin", _TTY())
    monkeypatch.setattr(w, "_prompt_query_again", lambda prev: "another show")
    monkeypatch.setattr(w, "_play_torrent_session", lambda *a, **k: w.ACTION_NEW_SEARCH)
    monkeypatch.setattr(w, "WatchRuntime", _FakeRuntime)
    monkeypatch.setattr(w, "load_config", _base_cfg)
    monkeypatch.setattr(w, "watch_stream", lambda query, **kw: calls.append({"query": query, **kw}) or 0)

    entry = {
        "title": "Frieren S01E03 1080p",
        "magnet": f"magnet:?xt=urn:btih:{HASH_A}",
        "infohash": HASH_A,
        "position": 500.0,
        "duration": 1400.0,
        "is_series": True,
        "season": 1,
        "episode": 3,
    }
    assert w.resume_from_history(entry) == 0
    assert calls[-1]["is_series"] is True

    # Single-file nearly finished episode searches for next episode
    from tream.utils import ui

    monkeypatch.setattr(ui, "select", lambda prompt, choices, **kw: "next_search")
    entry["position"] = 1350.0
    entry["single_file"] = True
    assert w.resume_from_history(entry) == 0
    assert "S01E04" in calls[-1]["query"]
    assert calls[-1]["is_series"] is True


def test_async_mpv_sub_add_and_watch_runtime_prestart(monkeypatch, tmp_path):
    from tream.commands import watch as w
    from tream.core import player as p

    sub_file = tmp_path / "sub.srt"
    sub_file.write_text("1\n00:00:00,000 --> 00:00:01,000\nHi\n", encoding="utf-8")

    sent_cmds: list[tuple[str, ...]] = []
    fake_sid = {"val": None}

    class _FakeIPC:
        def __init__(self, path):
            pass

        def connect(self):
            return True

        def close(self):
            pass

        def get_time_pos(self):
            return 10.0

        def get_duration(self):
            return 120.0

        def get_playlist_pos(self):
            return 0

        def get_property(self, name):
            if name == "track-list/count":
                return 2
            if name == "sid":
                return fake_sid["val"]
            return None

        def send_command(self, *args):
            sent_cmds.append(args)
            return True

    class _FakeProc:
        def wait(self):
            import time

            time.sleep(0.05)
            return 0

    monkeypatch.setattr(p, "MPVIPCClient", _FakeIPC)
    monkeypatch.setattr(p.subprocess, "Popen", lambda *a, **k: _FakeProc())

    runner = p.PlayerRunner(
        player_binary="mpv",
        buffer_bytes=1024,
        title="Test",
        subtitle_fetcher=lambda: sub_file,
    )
    runner.play("http://127.0.0.1:8090/stream/test.mp4")
    assert ("sub-add", str(sub_file), "select") in sent_cmds

    # When embedded subtitle is already active (sid=1), add as 'cached' instead of overriding
    sent_cmds.clear()
    fake_sid["val"] = 1
    runner2 = p.PlayerRunner(
        player_binary="mpv",
        buffer_bytes=1024,
        title="Test",
        subtitle_fetcher=lambda: sub_file,
    )
    runner2.play("http://127.0.0.1:8090/stream/test.mkv")
    assert ("sub-add", str(sub_file), "cached") in sent_cmds

    # Verify WatchRuntime.prestart runs silently without triggering spinner
    rt = w.WatchRuntime(_base_cfg(), None, None)
    monkeypatch.setattr(rt, "start", lambda quiet=False: not quiet or True)
    rt.prestart()
    import time

    time.sleep(0.05)
    assert rt._started is True


def test_throughput_score_prefers_lower_bitrate_and_handles_season_batches():
    from tream.providers.base import SearchResult
    from tream.utils.picker import sort_results

    bloated = SearchResult(
        title="Show S03E01 1080p CR WEB-DL DUAL",
        magnet=f"magnet:?xt=urn:btih:{HASH_A}",
        infohash=HASH_A,
        size=int(3.8 * 1024**3),
        seeders=37,
        leechers=4,
        provider="knaben",
        quality="1080P",
        category="Anime",
    )
    compact = SearchResult(
        title="Show S03E01 1080p AMZN WEB-DL",
        magnet=f"magnet:?xt=urn:btih:{HASH_B}",
        infohash=HASH_B,
        size=int(0.75 * 1024**3),
        seeders=15,
        leechers=0,
        provider="nyaa",
        quality="1080P",
        category="Anime",
    )
    season_pack = SearchResult(
        title="Show (Season 1) 1080p Batch 01-12",
        magnet=f"magnet:?xt=urn:btih:{HASH_A}",
        infohash=HASH_A,
        size=int(6.0 * 1024**3),
        seeders=80,
        leechers=5,
        provider="knaben",
        quality="1080P",
        category="Anime",
    )
    ordered = sort_results([bloated, compact, season_pack], "stable")
    assert ordered[0] is season_pack
    assert ordered.index(compact) < ordered.index(bloated)


def test_prepublish_polish_fixes(monkeypatch, tmp_path):
    from tream.commands import download as dl
    from tream.commands import watch as w
    from tream.core import player as p
    from tream.core import series as ser
    from tream.core import torrserver as ts
    from tream.utils import ui

    # 1. Path traversal guard in download destination paths
    dest_root = tmp_path / "downloads"
    escaped = dl._safe_dest_path(dest_root, "../../etc/passwd", "fallback.dat")
    assert escaped == dest_root.resolve() / "passwd"
    abs_escaped = dl._safe_dest_path(dest_root, "/tmp/evil.mkv", "fallback.dat")
    assert abs_escaped.is_relative_to(dest_root.resolve())
    normal = dl._safe_dest_path(dest_root, "Show/ep1.mkv", "fallback.dat")
    assert normal == dest_root.resolve() / "Show" / "ep1.mkv"

    # 2. Sample videos ignored when main video exists; single movie+subs stays movie session
    seasons = ser.group_and_sort_episodes([
        {"id": 1, "path": "Movie/Movie.2024.1080p.mp4", "length": 1_500_000_000},
        {"id": 2, "path": "Movie/sample.mp4", "length": 15_000_000},
        {"id": 3, "path": "Movie/Subs/en.srt", "length": 40_000},
        {"id": 4, "path": "Movie/poster.jpg", "length": 50_000},
    ])
    assert len(seasons) == 1
    assert len(seasons[1]) == 1
    assert seasons[1][0].file_id == 1

    called_mode: list[str] = []
    monkeypatch.setattr(w, "_play_movie_session", lambda *a, **k: called_mode.append("movie") or w.ACTION_DONE)
    monkeypatch.setattr(w, "_play_series_session", lambda *a, **k: called_mode.append("series") or w.ACTION_DONE)

    class _MovieWithExtrasClient(_FakeTSClient):
        def wait_for_files(self, infohash, timeout=30.0):
            return [
                {"id": 1, "path": "Sintel.mp4", "length": 140_000_000},
                {"id": 2, "path": "Subs/rum.srt", "length": 2000},
                {"id": 3, "path": "www.YTS.MX.jpg", "length": 50000},
            ]

    class _MovieRuntime(_FakeRuntime):
        def client(self):
            return _MovieWithExtrasClient()

    w._play_torrent_session(
        _MovieRuntime(),
        f"magnet:?xt=urn:btih:{HASH_A}",
        "Sintel",
        HASH_A,
        _base_cfg(),
        is_series=False,
        resume_seconds=0.0,
        forced_season=None,
        forced_episode=None,
        verbose=False,
        once=True,
        allow_result_loop=False,
    )
    assert called_mode == ["movie"]

    # 3. configure_settings skips redundant POST /settings set when settings already match
    posted_actions: list[str] = []

    class _FakeHttp:
        def post(self, url, json=None, **kw):
            posted_actions.append(json["action"])
            if json["action"] == "get":
                return SimpleNamespace(
                    status_code=200,
                    json=lambda: {
                        "CacheSize": 256 * 1024 * 1024,
                        "PreloadCache": 0,
                        "ConnectionsLimit": 800,
                        "UseDisk": False,
                        "DisableDHT": False,
                        "ReaderReadAHead": 95,
                        "ResponsiveMode": True,
                        "RetrackersMode": 1,
                        "DefaultTrackers": ts._DEFAULT_TORRSERVER_TRACKERS,
                        "TorrentDisconnectTimeout": 30,
                        "EnableLPD": True,
                        "DisableTCP": False,
                        "DisableUTP": False,
                        "DisablePEX": False,
                        "DisableUpload": False,
                    },
                )
            return SimpleNamespace(status_code=200)

    tsc = ts.TorrServerClient(port=8090)
    monkeypatch.setattr(tsc, "_http", lambda: _FakeHttp())
    assert tsc.configure_settings(buffer_bytes=256 * 1024 * 1024) is True
    assert posted_actions == ["get"]

    # 4. Full-pool multi-word `/` filter across pages in select()
    page_choices = [ui.Choice("Alpha 720p", "p1")]
    all_choices = [ui.Choice("Alpha 720p", "p1"), ui.Choice("[SubsPlease] Beta 1080p", "p2")]
    keys = iter(["/", "1", "0", "8", "0", " ", "b", "e", "t", "a", "ENTER"])
    monkeypatch.setattr(ui, "_read_ui_key", lambda resize_fd=None: next(keys))
    assert ui.select("Pick:", page_choices, filter_choices=all_choices) == "p2"

    # 5. MPVIPCClient skips async events and matches request_id
    class _FakeSock:
        def __init__(self):
            self.sent = []
            self.chunks = [
                b'{"event":"start-file"}\n{"event":"file-loaded"}\n{"data":42.5,"request_id":1,"error":"success"}\n'
            ]

        def sendall(self, data):
            self.sent.append(data)

        def recv(self, n):
            return self.chunks.pop(0) if self.chunks else b""

        def close(self):
            pass

    ipc = p.MPVIPCClient("/tmp/fake.sock")
    ipc._sock = _FakeSock()
    assert ipc.get_time_pos() == 42.5
