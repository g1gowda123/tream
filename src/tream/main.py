import argparse
import json
from pathlib import Path
import sys
from tream import __version__
from tream.utils.logging import init_logging, status
from tream.utils.magnet import looks_like_torrent_ref


def _split_providers(values: list[str] | None) -> list[str] | None:
    """Flatten repeated/comma-separated --provider values into a unique list."""
    if not values:
        return None
    out: list[str] = []
    for value in values:
        for part in value.split(","):
            name = part.strip().lower()
            if name and name not in out:
                out.append(name)
    return out or None


def _prompt_query() -> str:
    """Interactively ask for a search query when none was given."""
    from tream.utils.ui import text_prompt

    answer = text_prompt("Search:", instruction="(movie, series, or anime — Ctrl+C to exit)")
    return (answer or "").strip()


def _fail(message: str) -> int:
    status(message)
    return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tream",
        description="Fast, frictionless torrent streaming and download tool.",
        epilog="Subcommands:\n  config    Manage tream configuration (run 'tream config --help')",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        add_help=False,
    )
    parser.add_argument(
        "query_args",
        nargs="*",
        help="Search query, magnet/infohash, or command arguments",
    )
    parser.add_argument("-s", "--series", action="store_true", help="Search series, group episodes, pick an episode to stream")
    parser.add_argument("--anime", action="store_true", help="Anime preset (implies --series and defaults provider to nyaa)")
    parser.add_argument("-d", "--download", action="store_true", help="Download torrent files to a folder")
    parser.add_argument("-H", "--history", action="store_true", help="Show watch history and re-stream something")
    parser.add_argument("-c", "--continue", action="store_true", dest="continue_last", help="Resume the most recently watched item directly")
    parser.add_argument("--clear", action="store_true", help="Clear watch history (use together with -H)")
    parser.add_argument("-U", "--update", action="store_true", help="Update tream and its dependencies")
    parser.add_argument("--setup", action="store_true", help="Download TorrServer binary for this platform automatically")
    parser.add_argument("--doctor", action="store_true", help="Run environment diagnostics (TorrServer, player, providers)")
    parser.add_argument("--network", action="store_true", help="With --doctor: also test connectivity to each provider")
    parser.add_argument("-l", "--list", action="store_true", dest="list_only", help="Print ranked search results as a table (no prompts)")
    parser.add_argument("--once", action="store_true", help="Exit after playback instead of showing the follow-up menu")
    parser.add_argument("--magnet", default=None, help="Stream a magnet URI or infohash directly (skips search)")
    parser.add_argument("--pick", type=int, default=None, help="Select the Nth ranked result non-interactively (1-based)")
    parser.add_argument("-q", "--quality", default=None, help="Prefer resolution (e.g. 1080p, 720p, 4k, best)")
    parser.add_argument("--sub", action="store_true", help="Prefer SUB/DUAL audio releases")
    parser.add_argument("--dub", action="store_true", help="Prefer DUB/DUAL audio releases")
    parser.add_argument("--season", type=int, default=None, help="With -s: play this season non-interactively")
    parser.add_argument("--episode", type=int, default=None, help="With -s: play this episode non-interactively")
    parser.add_argument("-P", "--provider", action="append", default=None, dest="providers", help="Only use these providers for this run (repeatable / comma-separated)")
    parser.add_argument("--min-seeders", type=int, default=None, help="Hide results with fewer seeders than this")
    parser.add_argument("-b", "--buffer", default=None, help="Override buffer size for this run (e.g. 512M, 1G)")
    parser.add_argument("-p", "--player", default=None, help="Override player for this run (mpv or vlc)")
    parser.add_argument("-o", "--output", type=Path, default=None, help="With -d: folder to save downloads into")
    parser.add_argument("-a", "--all-files", action="store_true", help="With -d: download every file without prompting")
    parser.add_argument("--overwrite", action="store_true", help="With -d: re-download files even if they already exist")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Output search results or history as JSON (non-interactive)")
    parser.add_argument("-v", "--verbose", action="store_true", help="Write debug logs to the cache directory")
    parser.add_argument("-V", "--version", action="store_true", help="Show the tream version and exit")
    parser.add_argument("-h", "--help", action="store_true", dest="show_help", help="Show this message and exit")
    return parser


def run_cli(argv: list[str] | None = None) -> int:
    raw_argv = list(argv) if argv is not None else sys.argv[1:]

    if raw_argv and raw_argv[0] == "config":
        from tream.commands.config_cmd import config_app

        return config_app(raw_argv[1:])

    parser = build_parser()
    try:
        ns = parser.parse_intermixed_args(raw_argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2

    if ns.version:
        print(f"tream {__version__}")
        return 0

    if ns.show_help:
        parser.print_help()
        return 0

    init_logging(verbose=ns.verbose)

    for name, value in (("--pick", ns.pick), ("--season", ns.season), ("--episode", ns.episode)):
        if value is not None and value < 1:
            return _fail(f"{name} must be 1 or greater")
    if ns.min_seeders is not None and ns.min_seeders < 0:
        return _fail("--min-seeders must be 0 or greater")

    if ns.sub and ns.dub:
        return _fail("choose either --sub or --dub, not both")

    is_series = ns.series or ns.anime
    audio_flag = "SUB" if ns.sub else ("DUB" if ns.dub else None)

    provider_override = _split_providers(ns.providers)
    if provider_override:
        from tream.core.search import unknown_provider_names

        unknown = unknown_provider_names(provider_override)
        if unknown:
            return _fail(f"unknown provider(s): {', '.join(unknown)}")
    elif ns.anime:
        provider_override = ["nyaa"]

    try:
        if ns.setup:
            from tream.core.config import load_config
            from tream.core.torrserver import find_torrserver_binary, install_torrserver
            from tream.utils.logging import spinner

            configured_bin = load_config().get("general", {}).get("torrserver_binary", "torrserver")
            existing = find_torrserver_binary(configured_bin)
            if existing:
                status(f"TorrServer already available at {existing}")
                return 0
            with spinner("downloading torrserver..."):
                try:
                    path = install_torrserver()
                except Exception as err:
                    return _fail(f"failed to install torrserver: {err}")
            status(f"installed TorrServer to {path}")
            return 0

        if ns.doctor:
            from tream.commands.doctor import run_doctor

            return run_doctor(network=ns.network)

        if ns.update:
            from tream.commands.update import run_update

            return run_update()

        if ns.continue_last:
            from tream.commands.history import run_continue

            return run_continue(
                buffer_override=ns.buffer,
                player_override=ns.player,
                verbose=ns.verbose,
                once=ns.once,
            )

        if ns.history:
            from tream.commands.history import clear_history, load_history, run_history

            if ns.clear:
                removed = clear_history()
                return 0 if removed >= 0 else 1
            if ns.as_json:
                print(json.dumps(load_history(), indent=2))
                return 0
            return run_history(
                buffer_override=ns.buffer,
                player_override=ns.player,
                verbose=ns.verbose,
                once=ns.once,
            )

        if ns.clear:
            return _fail("--clear must be used together with -H/--history")

        if not ns.download:
            if ns.output is not None:
                return _fail("-o/--output can only be used together with -d/--download")
            if ns.all_files or ns.overwrite:
                return _fail("-a/--all-files and --overwrite can only be used together with -d/--download")

        args = list(ns.query_args or [])
        magnet_ref = ns.magnet
        if magnet_ref is None and len(args) == 1 and looks_like_torrent_ref(args[0]):
            magnet_ref = args[0]
            args = []

        if magnet_ref is not None:
            if ns.download:
                from tream.commands.download import download_magnet, resolve_download_target

                query, folder = resolve_download_target(args, explicit=ns.output)
                return download_magnet(
                    magnet_ref,
                    title=query,
                    target_folder=folder,
                    buffer_override=ns.buffer,
                    all_files=ns.all_files,
                    overwrite=ns.overwrite,
                )

            from tream.commands.watch import stream_magnet

            return stream_magnet(
                magnet_ref,
                title=" ".join(args),
                is_series=is_series,
                buffer_override=ns.buffer,
                player_override=ns.player,
                forced_season=ns.season,
                forced_episode=ns.episode,
                verbose=ns.verbose,
                once=ns.once,
            )

        if not args:
            if not sys.stdin.isatty():
                return _fail("no search query provided. Run 'tream --help' for usage.")
            query = _prompt_query()
            if not query:
                return 1
            args = [query]

        if ns.download:
            from tream.commands.download import resolve_download_target, run_download

            query, folder = resolve_download_target(args, explicit=ns.output)
            if not query:
                return _fail("no search query provided alongside the download folder")
            return run_download(
                query=query,
                target_folder=folder,
                buffer_override=ns.buffer,
                all_files=ns.all_files,
                overwrite=ns.overwrite,
                verbose=ns.verbose,
                pick_index=ns.pick,
                providers=provider_override,
                min_seeders=ns.min_seeders,
                quality=ns.quality,
                audio=audio_flag,
            )

        query = " ".join(args)

        if ns.as_json:
            import asyncio
            from dataclasses import asdict
            from tream.core.config import load_config
            from tream.core.search import search_all

            cfg = load_config()
            results = asyncio.run(
                search_all(query, cfg, providers_override=provider_override, min_seeders=ns.min_seeders)
            )
            print(json.dumps([asdict(r) for r in results], indent=2))
            return 0

        if ns.list_only:
            from tream.commands.watch import list_results

            return list_results(
                query,
                providers=provider_override,
                min_seeders=ns.min_seeders,
                quality=ns.quality,
                audio=audio_flag,
            )

        from tream.commands.watch import watch_stream

        return watch_stream(
            query=query,
            is_series=is_series,
            buffer_override=ns.buffer,
            player_override=ns.player,
            verbose=ns.verbose,
            pick_index=ns.pick,
            season=ns.season,
            episode=ns.episode,
            providers=provider_override,
            min_seeders=ns.min_seeders,
            once=ns.once,
            quality=ns.quality,
            audio=audio_flag,
        )
    except KeyboardInterrupt:
        from tream.core.torrserver import stop_torrserver

        status("\ncleaning up...")
        stop_torrserver()
        return 130


def app() -> None:
    """Console entry point for `tream`."""
    raise SystemExit(run_cli())


if __name__ == "__main__":
    app()
