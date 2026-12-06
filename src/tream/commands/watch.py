import asyncio
from pathlib import Path
import re
import sys
import tempfile
import threading
from typing import Any
import httpx
from tream.core.config import load_config
from tream.core.player import PlayerRunner, detect_player
from tream.core.search import get_last_failed_providers, search_all
from tream.core.series import (
    EpisodeInfo,
    VIDEO_EXTENSIONS,
    build_season_playlist,
    find_episode,
    get_resume_by_title,
    get_resume_position,
    group_and_sort_episodes,
    normalize_series_title,
    save_resume_position,
)
from tream.core.torrserver import (
    TorrServerClient,
    ensure_torrserver_binary,
    find_torrserver_binary,
    install_torrserver,
    spawn_torrserver,
    stop_torrserver,
)
from tream.utils.cache import parse_buffer_size
from tream.utils.logging import spinner, status
from tream.utils.magnet import parse_magnet
from tream.utils.picker import (
    filter_results_by_flags,
    interactive_pick_result,
    pick_by_index,
    print_results_table,
)

# Post-playback actions
ACTION_RESUME = "resume"
ACTION_NEXT = "next"
ACTION_PICK_EPISODE = "pick_episode"
ACTION_BACK = "back_results"
ACTION_NEW_SEARCH = "new_search"
ACTION_QUIT = "quit"
ACTION_DONE = "done"

# Show one flat episode list (instead of season -> episode prompts) when the
# torrent has this many episodes or fewer across all seasons.
FLAT_PICKER_LIMIT = 60
_SUBTITLE_EXTENSIONS = {".srt", ".ass", ".ssa", ".vtt"}


def _find_torrent_subtitle(
    files: list[dict[str, Any]] | None,
    video_path: str,
    cfg: dict[str, Any],
    season: int | None = None,
    episode: int | None = None,
) -> dict[str, Any] | None:
    """Find a subtitle file bundled inside the torrent matching the video/episode."""
    if not files:
        return None
    sub_files = [
        f
        for f in files
        if Path(str(f.get("path") or f.get("Path") or "")).suffix.lower() in _SUBTITLE_EXTENSIONS
    ]
    if not sub_files:
        return None

    v_stem = Path(video_path).stem.lower()
    langs = [str(l).lower() for l in cfg.get("subtitles", {}).get("languages", ["en"])]
    ep_tag = f"s{season:02d}e{episode:02d}" if season and episode else ""

    def _score(f: dict[str, Any]) -> tuple[int, int, int]:
        p = str(f.get("path") or f.get("Path") or "")
        stem = Path(p).stem.lower()
        exact_stem = 1 if (v_stem and (stem == v_stem or stem.startswith(v_stem + "."))) else 0
        ep_match = 1 if (ep_tag and ep_tag in stem) else 0
        lang_match = 1 if any(re.search(rf"\b{re.escape(l)}(?:g|us)?\b", p.lower()) for l in langs) else 0
        return (exact_stem, ep_match, lang_match)

    ranked = sorted(sub_files, key=_score, reverse=True)
    best = ranked[0]
    best_score = _score(best)
    # For single-video torrents with one/few subs, allow matching by language or sole subtitle
    if best_score[0] or best_score[1] or (season is None and len(sub_files) <= 3):
        return best
    return None


def _download_torrent_subtitle(
    client: TorrServerClient,
    infohash: str,
    sub_entry: dict[str, Any] | None,
) -> Path | None:
    """Fetch a small subtitle file bundled in the torrent to a local temp path."""
    if not sub_entry:
        return None
    try:
        fid = int(sub_entry.get("id", sub_entry.get("Id", 0)))
        sub_name = Path(str(sub_entry.get("path") or sub_entry.get("Path") or "sub.srt")).name
        url = client.get_stream_url(infohash, file_id=fid, filename=sub_name)
        with httpx.Client(timeout=8.0, follow_redirects=True) as http:
            resp = http.get(url)
            if resp.status_code != 200 or not resp.content:
                return None
        sub_dir = Path(tempfile.gettempdir()) / "tream_subs"
        sub_dir.mkdir(parents=True, exist_ok=True)
        out = sub_dir / f"tream_tor_{infohash[:8]}_{fid}_{sub_name}"
        out.write_bytes(resp.content)
        return out
    except Exception:
        return None


def _find_primary_file(files: list[dict[str, Any]]) -> dict[str, Any]:
    """Find the largest video file or largest overall file."""
    video_files: list[dict[str, Any]] = []
    for f in files:
        p = f.get("path") or f.get("Path") or ""
        if Path(p).suffix.lower() in VIDEO_EXTENSIONS:
            video_files.append(f)

    candidate_pool = video_files if video_files else files
    if not candidate_pool:
        return {}

    return max(candidate_pool, key=lambda f: int(f.get("length", f.get("Length", 0))))


def _format_seconds(seconds: float) -> str:
    sec = int(seconds)
    hours = sec // 3600
    minutes = (sec % 3600) // 60
    secs = sec % 60
    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


class WatchRuntime:
    """Player/TorrServer setup that can be reused across several playbacks in one session."""

    def __init__(self, cfg: dict[str, Any], buffer_override: str | None, player_override: str | None) -> None:
        self.cfg = cfg
        self.player_binary = ""
        self.buf_bytes = 0
        self.port = cfg.get("general", {}).get("torrserver_port", 8090)
        self.error = ""
        self.last_loaded_infohash: str = ""
        self._buffer_override = buffer_override
        self._player_override = player_override
        self._client: TorrServerClient | None = None
        self._started: bool = False
        self._start_lock = threading.Lock()
        self._bg_started: bool = False

    def prestart(self) -> None:
        """Warm up player/TorrServer silently in background while the user picks a torrent."""
        if self._started or self._bg_started:
            return
        self._bg_started = True
        threading.Thread(target=self.ensure_started, kwargs={"quiet": True}, daemon=True).start()

    def ensure_started(self, quiet: bool = False) -> bool:
        with self._start_lock:
            if self._started:
                return True
            ok = self.start(quiet=quiet)
            if ok:
                self._started = True
            return ok

    def start(self, quiet: bool = False) -> bool:
        try:
            self.player_binary = detect_player(
                self._player_override or self.cfg.get("general", {}).get("player")
            )
        except FileNotFoundError as err:
            self.error = str(err)
            return False

        buf_str = self._buffer_override or self.cfg.get("playback", {}).get("buffer", "256M")
        try:
            self.buf_bytes = parse_buffer_size(buf_str)
        except ValueError as err:
            self.error = f"invalid buffer size: {err}"
            return False

        configured_bin = self.cfg.get("general", {}).get("torrserver_binary", "torrserver")
        if quiet:
            torrserver_bin = find_torrserver_binary(configured_bin)
            if torrserver_bin is None:
                return False
        else:
            try:
                torrserver_bin = ensure_torrserver_binary(configured_bin)
            except Exception as err:
                self.error = f"failed to download torrserver: {err}"
                return False

        def _boot() -> bool:
            try:
                spawn_torrserver(port=self.port, binary_path=torrserver_bin)
                return True
            except Exception as err:
                self.error = f"failed to start torrserver: {err}"
                return False

        if quiet:
            if not _boot():
                return False
        else:
            with spinner("starting torrserver..."):
                if not _boot():
                    return False

        self._configure_client()
        self._started = True
        return True

    def _configure_client(self) -> TorrServerClient:
        playback = self.cfg.get("playback", {})
        client = TorrServerClient(port=self.port)
        client.configure_settings(
            buffer_bytes=self.buf_bytes,
            preload_cache=playback.get("preload_cache", 0),
            connections_limit=playback.get("connections_limit", 800),
            enable_dht=playback.get("enable_dht", True),
            responsive_mode=playback.get("responsive_mode", True),
        )
        self._client = client
        return client

    def client(self) -> TorrServerClient:
        if self._client is not None:
            return self._client
        return self._configure_client()

    def stop(self) -> None:
        with self._start_lock:
            if self._client is not None:
                self._client.close()
                self._client = None
            if self._started:
                stop_torrserver()
                self._started = False


def _report_failed_providers() -> None:
    failed = get_last_failed_providers()
    if failed:
        status(f"note: {', '.join(failed)} failed or timed out")


def watch_stream(
    query: str,
    is_series: bool = False,
    buffer_override: str | None = None,
    player_override: str | None = None,
    verbose: bool = False,
    pick_index: int | None = None,
    season: int | None = None,
    episode: int | None = None,
    providers: list[str] | None = None,
    min_seeders: int | None = None,
    once: bool = False,
    quality: str | None = None,
    audio: str | None = None,
) -> int:
    """Core flow: search, pick, stream, then offer to keep going. Returns an exit code."""
    cfg = load_config()
    runtime = WatchRuntime(cfg, buffer_override, player_override)

    try:
        current_query = query
        while True:
            with spinner("searching indexes..."):
                results = asyncio.run(
                    search_all(current_query, cfg, providers_override=providers, min_seeders=min_seeders)
                )
            _report_failed_providers()
            if not results:
                status("no results found")
                return 1

            results = filter_results_by_flags(results, quality=quality, audio=audio)

            if pick_index is None:
                prestart_fn = getattr(runtime, "prestart", None)
                if prestart_fn is not None:
                    prestart_fn()

            action = _result_pick_loop(
                runtime,
                current_query,
                results,
                cfg,
                is_series=is_series,
                pick_index=pick_index,
                season=season,
                episode=episode,
                verbose=verbose,
                once=once,
            )
            # Only the first result selection uses --pick; anything after that is a picker
            pick_index = None

            if action == ACTION_NEW_SEARCH:
                new_query = _prompt_query_again(current_query)
                if not new_query:
                    return 0
                current_query = new_query
                continue
            return 0
    finally:
        runtime.stop()


def _result_pick_loop(
    runtime: WatchRuntime,
    query: str,
    results: list[Any],
    cfg: dict[str, Any],
    is_series: bool,
    pick_index: int | None,
    season: int | None,
    episode: int | None,
    verbose: bool,
    once: bool,
) -> str:
    """Pick a result and play it, looping back to the picker when requested."""
    while True:
        if pick_index is not None:
            try:
                chosen = pick_by_index(results, pick_index)
            except IndexError as err:
                status(f"{err}")
                status("run 'tream --list <query>' to see the ranked results")
                return ACTION_QUIT
            status(f"selected: {chosen.title} [{chosen.quality}] S:{chosen.seeders}")
        else:
            chosen = interactive_pick_result(query, results, page_size=10)
            if not chosen:
                return ACTION_QUIT

        action = _play_torrent_session(
            runtime,
            chosen.magnet,
            chosen.title,
            chosen.infohash,
            cfg,
            is_series=is_series,
            resume_seconds=0.0,
            forced_season=season,
            forced_episode=episode,
            verbose=verbose,
            once=once,
            allow_result_loop=True,
        )
        if action == ACTION_BACK:
            continue
        return action


def stream_magnet(
    magnet_or_hash: str,
    title: str = "",
    is_series: bool = False,
    buffer_override: str | None = None,
    player_override: str | None = None,
    resume_seconds: float = 0.0,
    forced_season: int | None = None,
    forced_episode: int | None = None,
    verbose: bool = False,
    once: bool = False,
) -> int:
    """Stream a magnet URI, raw infohash, or .torrent URL directly without searching."""
    try:
        info = parse_magnet(magnet_or_hash)
    except ValueError as err:
        status(f"invalid magnet/infohash: {err}")
        return 1

    cfg = load_config()
    runtime = WatchRuntime(cfg, buffer_override, player_override)
    if not runtime.start():
        status(runtime.error)
        return 1

    try:
        action = _play_torrent_session(
            runtime,
            info.raw_uri,
            title.strip() or info.name or info.infohash,
            info.infohash,
            cfg,
            is_series=is_series,
            resume_seconds=resume_seconds,
            forced_season=forced_season,
            forced_episode=forced_episode,
            verbose=verbose,
            once=once,
            allow_result_loop=False,
        )
    finally:
        runtime.stop()

    if action == ACTION_NEW_SEARCH:
        new_query = _prompt_query_again("")
        if new_query:
            return watch_stream(
                new_query,
                is_series=is_series,
                buffer_override=buffer_override,
                player_override=player_override,
                verbose=verbose,
                once=once,
            )
    return 0


def _play_torrent_session(
    runtime: WatchRuntime,
    magnet: str,
    title: str,
    infohash: str,
    cfg: dict[str, Any],
    is_series: bool,
    resume_seconds: float,
    forced_season: int | None,
    forced_episode: int | None,
    verbose: bool,
    once: bool,
    allow_result_loop: bool,
    files: list[dict[str, Any]] | None = None,
) -> str:
    """Load one torrent and play it, returning the post-playback action."""
    starter = getattr(runtime, "ensure_started", runtime.start)
    if not starter():
        err = getattr(runtime, "error", "")
        if err:
            status(err)
        return ACTION_QUIT

    client = runtime.client()

    # Drop the previously streamed torrent when switching to a different one
    if runtime.last_loaded_infohash and runtime.last_loaded_infohash != infohash.lower():
        client.drop_torrent(runtime.last_loaded_infohash)
        runtime.last_loaded_infohash = ""

    with spinner("fetching torrent metadata..."):
        try:
            client.add_torrent(magnet, title)
            files = client.wait_for_files(infohash, timeout=40.0)
        except TimeoutError:
            status("metadata timeout; torrent has no active seeders")
            return ACTION_DONE
        except Exception as err:
            status(f"failed to load torrent: {err}")
            return ACTION_DONE
    runtime.last_loaded_infohash = infohash.lower()

    if is_series or cfg.get("series", {}).get("auto_group", True):
        seasons = group_and_sort_episodes(files)
        total_videos = sum(len(v) for v in seasons.values())
        if seasons and (is_series or total_videos > 1):
            return _play_series_session(
                runtime,
                client,
                seasons,
                magnet,
                title,
                infohash,
                cfg,
                resume_seconds,
                forced_season,
                forced_episode,
                verbose,
                once,
                allow_result_loop,
                files=files,
            )

    return _play_movie_session(
        runtime,
        client,
        files,
        magnet,
        title,
        infohash,
        cfg,
        resume_seconds,
        verbose,
        once,
        allow_result_loop,
    )


def _supports_async_subtitles(player_binary: str) -> bool:
    return bool(
        player_binary
        and not player_binary.startswith("android:")
        and "mpv" in Path(player_binary).stem.lower()
    )


def _play_movie_session(
    runtime: WatchRuntime,
    client: TorrServerClient,
    files: list[dict[str, Any]],
    magnet: str,
    title: str,
    infohash: str,
    cfg: dict[str, Any],
    resume_seconds: float,
    verbose: bool,
    once: bool,
    allow_result_loop: bool,
) -> str:
    from tream.commands.history import add_history_entry

    primary_file = _find_primary_file(files)
    file_id = int(primary_file.get("id", primary_file.get("Id", 0)))
    video_rel = str(primary_file.get("path") or primary_file.get("Path") or "video.mkv")
    filename = Path(video_rel).name
    start_pos = resume_seconds

    while True:
        stream_url = client.get_stream_url(infohash, file_id=file_id, filename=filename)
        bundled_entry = _find_torrent_subtitle(files, video_rel, cfg)
        sub_file: Path | None = None
        sub_fetcher = None
        if _supports_async_subtitles(runtime.player_binary):
            def _movie_sub_fetcher(entry=bundled_entry) -> Path | None:
                return _download_torrent_subtitle(client, infohash, entry) or _fetch_subtitles_safe(title, cfg)

            sub_fetcher = _movie_sub_fetcher
        else:
            if start_pos <= 0.0 and cfg.get("playback", {}).get("prewarm", True):
                threading.Thread(target=_prewarm_stream, args=(stream_url,), daemon=True).start()
            sub_file = _download_torrent_subtitle(client, infohash, bundled_entry) or _fetch_subtitles_safe(title, cfg)

        status("buffering...")
        runner = PlayerRunner(
            player_binary=runtime.player_binary,
            buffer_bytes=runtime.buf_bytes,
            title=title,
            resume_seconds=start_pos,
            subtitle_file=sub_file,
            verbose=verbose,
            subtitle_fetcher=sub_fetcher,
        )

        final_pos = runner.play(stream_url, is_playlist=False)

        add_history_entry(
            title=title,
            magnet=magnet,
            infohash=infohash,
            position_seconds=final_pos,
            is_series=False,
            duration_seconds=getattr(runner, "last_duration", 0.0),
        )

        if once or not sys.stdin.isatty():
            return ACTION_DONE

        action, _ = _post_play_menu(
            title, final_pos=final_pos, next_ep=None, allow_result_loop=allow_result_loop
        )
        if action == ACTION_RESUME:
            start_pos = final_pos if final_pos > 5.0 else 0.0
            continue
        return action


def _play_series_session(
    runtime: WatchRuntime,
    client: TorrServerClient,
    seasons: dict[int, list[EpisodeInfo]],
    magnet: str,
    title: str,
    infohash: str,
    cfg: dict[str, Any],
    resume_seconds: float,
    forced_season: int | None,
    forced_episode: int | None,
    verbose: bool,
    once: bool,
    allow_result_loop: bool,
    files: list[dict[str, Any]] | None = None,
) -> str:
    from tream.commands.history import add_history_entry

    resume_state = get_resume_position(infohash) or get_resume_by_title(title)

    # Start fetching the target episode while the user is picking (or before player spawns)
    _start_prewarm(
        client,
        infohash,
        seasons,
        cfg,
        resume_state,
        forced_season=forced_season,
        forced_episode=forced_episode,
    )

    selected_ep = _select_episode(seasons, forced_season, forced_episode, infohash, title=title)
    if selected_ep is None:
        return ACTION_DONE

    start_pos = resume_seconds
    if (
        resume_state
        and resume_state.get("season") == selected_ep.season
        and resume_state.get("episode") == selected_ep.episode
        and start_pos == 0.0
    ):
        start_pos = float(resume_state.get("timestamp", 0.0))

    total_episodes = sum(len(v) for v in seasons.values())

    while True:
        episodes = seasons[selected_ep.season]
        ep_index = episodes.index(selected_ep)

        playlist_path = build_season_playlist(
            episodes,
            start_index=0,
            base_stream_url_getter=lambda fid, fn: client.get_stream_url(infohash, file_id=fid, filename=fn),
        )

        bundled_entry = _find_torrent_subtitle(
            files,
            selected_ep.path,
            cfg,
            season=selected_ep.season,
            episode=selected_ep.episode,
        )
        sub_file: Path | None = None
        sub_fetcher = None
        sub_query = title if len(selected_ep.title.split()) < 2 else selected_ep.title
        ep_s = selected_ep.season
        ep_n = selected_ep.episode
        if _supports_async_subtitles(runtime.player_binary):
            def _ep_sub_fetcher(entry=bundled_entry, q=sub_query, s=ep_s, e=ep_n) -> Path | None:
                return _download_torrent_subtitle(client, infohash, entry) or _fetch_subtitles_safe(
                    q, cfg, season=s, episode=e
                )

            sub_fetcher = _ep_sub_fetcher
        else:
            sub_file = _download_torrent_subtitle(client, infohash, bundled_entry) or _fetch_subtitles_safe(
                sub_query,
                cfg,
                season=ep_s,
                episode=ep_n,
            )

        status("buffering...")
        runner = PlayerRunner(
            player_binary=runtime.player_binary,
            buffer_bytes=runtime.buf_bytes,
            title=f"{title} - {selected_ep.display_name}",
            resume_seconds=start_pos,
            subtitle_file=sub_file,
            verbose=verbose,
            playlist_start=ep_index,
            subtitle_fetcher=sub_fetcher,
        )

        try:
            final_pos = runner.play(str(playlist_path), is_playlist=True)
        finally:
            try:
                playlist_path.unlink(missing_ok=True)
            except OSError:
                pass

        # MPV may have auto-advanced/stepped through the season playlist; remember the
        # episode that actually ended so resume/history point at the right one.
        if runner.last_playlist_pos is not None:
            ended_index = max(0, min(runner.last_playlist_pos, len(episodes) - 1))
            selected_ep = episodes[ended_index]
            ep_index = ended_index

        dur = getattr(runner, "last_duration", 0.0)
        save_resume_position(
            infohash=infohash,
            season=selected_ep.season,
            episode=selected_ep.episode,
            file_id=selected_ep.file_id,
            timestamp=final_pos,
            title=title,
            duration=dur,
        )

        add_history_entry(
            title=title,
            magnet=magnet,
            infohash=infohash,
            position_seconds=final_pos,
            is_series=True,
            season=selected_ep.season,
            episode=selected_ep.episode,
            duration_seconds=dur,
            single_file=(total_episodes == 1),
        )

        if once or not sys.stdin.isatty():
            return ACTION_DONE

        next_ep = episodes[ep_index + 1] if ep_index + 1 < len(episodes) else None
        action, target_ep = _post_play_menu(
            title,
            final_pos=final_pos,
            next_ep=next_ep,
            allow_result_loop=allow_result_loop,
            current_ep=selected_ep,
            allow_episode_pick=total_episodes > 1,
        )

        if action == ACTION_RESUME:
            start_pos = final_pos if final_pos > 5.0 else 0.0
            continue
        if action == ACTION_NEXT and target_ep is not None:
            selected_ep = target_ep
            start_pos = 0.0
            continue
        if action == ACTION_PICK_EPISODE:
            resume_state = get_resume_position(infohash) or get_resume_by_title(title)
            new_ep = _select_episode(seasons, None, None, infohash, title=title)
            if new_ep is None:
                return ACTION_DONE
            selected_ep = new_ep
            start_pos = 0.0
            if (
                resume_state
                and resume_state.get("season") == selected_ep.season
                and resume_state.get("episode") == selected_ep.episode
            ):
                start_pos = float(resume_state.get("timestamp", 0.0))
            continue
        return action


def _select_episode(
    seasons: dict[int, list[EpisodeInfo]],
    forced_season: int | None,
    forced_episode: int | None,
    infohash: str,
    title: str = "",
) -> EpisodeInfo | None:
    """Resolve the episode to play, prompting only when necessary."""
    season_keys = sorted(seasons.keys())
    resume_state = get_resume_position(infohash) or (get_resume_by_title(title) if title else None)

    if forced_episode is not None and forced_season is None:
        matched = find_episode(seasons, None, forced_episode)
        if matched is not None:
            return matched
        status(f"episode {forced_episode} not found in this torrent; choose one manually")

    if forced_season is not None:
        if forced_season not in seasons:
            available = ", ".join(str(s) for s in season_keys)
            status(f"season {forced_season} not found (available: {available})")
            return None
        if forced_episode is not None:
            matched = find_episode(seasons, forced_season, forced_episode)
            if matched is not None:
                return matched
            status(f"episode {forced_episode} not found in season {forced_season}; choose one manually")
        episodes = seasons[forced_season]
        if len(episodes) == 1:
            return episodes[0]
        if not sys.stdin.isatty():
            status("no interactive terminal; specify --episode N to choose non-interactively")
            return None
        return _prompt_episode(episodes, forced_season, resume_state)

    if not sys.stdin.isatty():
        status("no interactive terminal; specify --season N and --episode N to choose non-interactively")
        return None

    total_episodes = sum(len(v) for v in seasons.values())
    if len(season_keys) > 1 and total_episodes <= FLAT_PICKER_LIMIT:
        return _prompt_episode_flat(seasons, resume_state)

    chosen_season = season_keys[0]
    if len(season_keys) > 1:
        from tream.utils.ui import Choice, select

        season_choices = [
            Choice(title=f"Season {s} ({len(seasons[s])} episodes)", value=s)
            for s in season_keys
        ]
        season_choices.append(Choice(title="[Cancel]", value=None))
        try:
            s_ans = select("Select season:", choices=season_choices)
        except (KeyboardInterrupt, EOFError):
            return None
        if s_ans is None:
            return None
        chosen_season = s_ans

    episodes = seasons[chosen_season]
    if len(episodes) == 1:
        return episodes[0]
    return _prompt_episode(episodes, chosen_season, resume_state)


def _episode_label(ep: EpisodeInfo, resume_state: dict[str, Any] | None) -> str:
    label = ep.display_name
    if (
        resume_state
        and resume_state.get("episode") == ep.episode
        and resume_state.get("season") == ep.season
    ):
        label += f"  (resume {_format_seconds(float(resume_state.get('timestamp', 0.0)))})"
    return label


def _prompt_episode(
    episodes: list[EpisodeInfo],
    chosen_season: int,
    resume_state: dict[str, Any] | None,
) -> EpisodeInfo | None:
    from tream.utils.ui import Choice, select

    ep_choices: list[Any] = [
        Choice(title=_episode_label(ep, resume_state), value=ep) for ep in episodes
    ]
    ep_choices.append(Choice(title="[Cancel]", value=None))

    try:
        selected_ep = select(
            f"Select episode (Season {chosen_season}):",
            choices=ep_choices,
        )
    except (KeyboardInterrupt, EOFError):
        return None
    return selected_ep


def _prompt_episode_flat(
    seasons: dict[int, list[EpisodeInfo]],
    resume_state: dict[str, Any] | None,
) -> EpisodeInfo | None:
    """One episode list spanning all seasons, with separators per season."""
    from tream.utils.ui import Choice, Separator, select

    choices: list[Any] = []
    for season_num in sorted(seasons):
        choices.append(Separator(f"── Season {season_num} ──"))
        for ep in seasons[season_num]:
            choices.append(Choice(title=_episode_label(ep, resume_state), value=ep))
    choices.append(Choice(title="[Cancel]", value=None))

    try:
        selected_ep = select("Select episode:", choices=choices)
    except (KeyboardInterrupt, EOFError):
        return None
    return selected_ep


def _post_play_menu(
    title: str,
    final_pos: float,
    next_ep: EpisodeInfo | None,
    allow_result_loop: bool,
    current_ep: EpisodeInfo | None = None,
    allow_episode_pick: bool = False,
) -> tuple[str, EpisodeInfo | None]:
    """Ask what to do after playback ends. Returns (action, target_episode)."""
    from tream.utils.ui import Choice, select

    if final_pos > 5.0:
        what = current_ep.display_name if current_ep else title
        resume_label = f"Resume {what} from {_format_seconds(final_pos)}"
    else:
        resume_label = "Play again from start"

    choices: list[Any] = [Choice(title=resume_label, value=(ACTION_RESUME, None))]
    if next_ep is not None:
        choices.append(
            Choice(title=f"Next episode: {next_ep.display_name}", value=(ACTION_NEXT, next_ep))
        )
    if allow_episode_pick:
        choices.append(Choice(title="Pick another episode", value=(ACTION_PICK_EPISODE, None)))
    if allow_result_loop:
        choices.append(Choice(title="Pick another result", value=(ACTION_BACK, None)))
    choices.append(Choice(title="New search", value=(ACTION_NEW_SEARCH, None)))
    choices.append(Choice(title="Quit tream", value=(ACTION_QUIT, None)))

    try:
        selection = select("Playback finished — what next?", choices=choices)
    except (KeyboardInterrupt, EOFError):
        return ACTION_QUIT, None

    if not selection:
        return ACTION_QUIT, None
    return selection


def _prompt_query_again(previous: str) -> str:
    from tream.utils.ui import text_prompt

    answer = text_prompt("Search:", default=previous)
    return (answer or "").strip()


def _pick_prewarm_episode(
    seasons: dict[int, list[EpisodeInfo]],
    resume_state: dict[str, Any] | None,
    forced_season: int | None = None,
    forced_episode: int | None = None,
) -> EpisodeInfo | None:
    """Choose the episode worth preloading: forced target, resume target, else first."""
    if forced_episode is not None:
        matched = find_episode(seasons, forced_season, forced_episode)
        if matched is not None:
            return matched
    elif forced_season is not None and seasons.get(forced_season):
        return seasons[forced_season][0]

    if resume_state:
        try:
            matched = find_episode(
                seasons,
                int(resume_state.get("season") or 0) or None,
                int(resume_state.get("episode") or 0),
            )
        except (TypeError, ValueError):
            matched = None
        if matched is not None:
            return matched

    if not seasons:
        return None
    first_season = min(seasons)
    episodes = seasons[first_season]
    return episodes[0] if episodes else None


def _start_prewarm(
    client: TorrServerClient,
    infohash: str,
    seasons: dict[int, list[EpisodeInfo]],
    cfg: dict[str, Any],
    resume_state: dict[str, Any] | None = None,
    forced_season: int | None = None,
    forced_episode: int | None = None,
) -> None:
    """Begin fetching the target episode when it is already known (forced, resumed, or single-file)."""
    if not cfg.get("playback", {}).get("prewarm", True):
        return

    total_episodes = sum(len(v) for v in seasons.values())
    if total_episodes > 1 and forced_episode is None and not resume_state:
        return

    target = _pick_prewarm_episode(
        seasons,
        resume_state,
        forced_season=forced_season,
        forced_episode=forced_episode,
    )
    if target is None:
        return

    url = client.get_stream_url(infohash, file_id=target.file_id, filename=Path(target.path).name)
    threading.Thread(target=_prewarm_stream, args=(url,), daemon=True).start()


def _prewarm_stream(url: str) -> None:
    """Fetch a small chunk of the stream to nudge TorrServer into downloading pieces."""
    try:
        headers = {"Range": "bytes=0-262143"}
        timeout = httpx.Timeout(20.0, connect=5.0, read=20.0)
        with httpx.stream("GET", url, headers=headers, timeout=timeout) as resp:
            resp.raise_for_status()
            for _ in resp.iter_bytes(chunk_size=65536):
                break
    except Exception:
        pass


def _fetch_subtitles_safe(
    title: str,
    cfg: dict[str, Any],
    season: int | None = None,
    episode: int | None = None,
) -> Path | None:
    """Fetch subtitles without ever failing the playback flow."""
    if not cfg.get("subtitles", {}).get("enabled", True):
        return None
    try:
        from tream.utils.subtitles import fetch_subtitles

        return fetch_subtitles(title, config=cfg, season=season, episode=episode)
    except Exception:
        return None


def resume_from_history(
    entry: dict[str, Any],
    buffer_override: str | None = None,
    player_override: str | None = None,
    verbose: bool = False,
    once: bool = False,
) -> int:
    """Re-stream an item selected from watch history."""
    magnet = entry.get("magnet", "")
    infohash = entry.get("infohash", "")
    title = entry.get("title", "Unknown")
    pos = float(entry.get("position", 0.0))
    duration = float(entry.get("duration", 0.0))
    is_series = bool(entry.get("is_series", False))
    season: int | None = entry.get("season", 1)
    episode: int | None = entry.get("episode", 1)

    is_single_file = bool(entry.get("single_file", False))

    if is_series and duration > 0 and pos >= duration * 0.9 and sys.stdin.isatty():
        from tream.utils.ui import Choice, select

        next_s = int(season or 1)
        next_e = int(episode or 1) + 1
        ep_tag = f"S{next_s:02d}E{int(episode or 1):02d}"
        next_tag = f"S{next_s:02d}E{next_e:02d}"
        choices = []
        if is_single_file:
            choices.append(Choice(title=f"Search next episode ({next_tag})", value="next_search"))
        else:
            choices.append(Choice(title=f"Play next episode ({next_tag})", value="next"))
            choices.append(Choice(title="Pick another episode", value="pick"))
        choices.extend([
            Choice(title=f"Replay {ep_tag} from start", value="replay"),
            Choice(title=f"Resume {ep_tag} from {_format_seconds(pos)}", value="resume"),
            Choice(title="[Cancel]", value=None),
        ])
        try:
            choice = select(f"{title} ({ep_tag} nearly finished):", choices=choices)
        except (KeyboardInterrupt, EOFError):
            return 0
        if choice is None:
            return 0
        if choice == "next_search":
            base_show = normalize_series_title(title) or title
            return watch_stream(
                f"{base_show} {next_tag}",
                is_series=True,
                buffer_override=buffer_override,
                player_override=player_override,
                verbose=verbose,
                once=once,
            )
        if choice == "next":
            episode = next_e
            pos = 0.0
        elif choice == "pick":
            season = None
            episode = None
            pos = 0.0
        elif choice == "replay":
            pos = 0.0

    cfg = load_config()
    runtime = WatchRuntime(cfg, buffer_override, player_override)

    try:
        return_value = _play_torrent_session(
            runtime,
            magnet,
            title,
            infohash,
            cfg,
            is_series=is_series,
            resume_seconds=pos,
            forced_season=season,
            forced_episode=episode,
            verbose=verbose,
            once=once,
            allow_result_loop=False,
        )
    finally:
        runtime.stop()

    if return_value == ACTION_NEW_SEARCH:
        new_query = _prompt_query_again("")
        if new_query:
            return watch_stream(
                new_query,
                is_series=is_series,
                buffer_override=buffer_override,
                player_override=player_override,
                verbose=verbose,
                once=once,
            )
    return 0


def list_results(
    query: str,
    providers: list[str] | None = None,
    min_seeders: int | None = None,
    quality: str | None = None,
    audio: str | None = None,
) -> int:
    """Print ranked search results as a table without any prompts."""
    cfg = load_config()
    with spinner("searching indexes..."):
        results = asyncio.run(
            search_all(query, cfg, providers_override=providers, min_seeders=min_seeders)
        )
    _report_failed_providers()
    if results:
        results = filter_results_by_flags(results, quality=quality, audio=audio)
    print_results_table(query, results)
    return 0 if results else 1
