import math
import re
import sys
from typing import Any
from tream.providers.base import SearchResult
from tream.utils.logging import get_console, status

SORT_MODES: dict[str, str] = {
    "seeders": "Most seeders",
    "stable": "Most stable",
    "size": "Largest size",
    "size_asc": "Smallest size",
    "quality": "Best resolution",
    "title": "Title (A-Z)",
}

_QUALITY_RANK_RE = re.compile(r"(\d{3,4})\s*P\b")
_QUALITY_ALIASES = {"4K": 2160, "UHD": 2160, "FHD": 1080, "HD": 720}


def quality_rank(quality: str) -> int:
    """Map a quality string (e.g. '1080P', '4K') to a numeric resolution rank."""
    q = (quality or "").strip().upper()
    if not q:
        return 0
    if q in _QUALITY_ALIASES:
        return _QUALITY_ALIASES[q]
    match = _QUALITY_RANK_RE.search(q)
    if match:
        return int(match.group(1))
    return 0


_SEASON_RANGE_RE = re.compile(r"\bs(\d{1,2})\s*[-~]\s*s?(\d{1,2})\b", re.IGNORECASE)
_BATCH_RANGE_RE = re.compile(r"\b(\d{1,3})\s*[-~]\s*(\d{1,3})\b")
_BATCH_RE = re.compile(
    r"\b(?:batch|complete|season\s*\d+)\b|\bs\d{1,2}\b(?![eE]\d)",
    re.IGNORECASE,
)


def _effective_file_size_gb(result: SearchResult) -> float:
    """Estimate per-episode/file size in GB, accounting for batch/multi-season packs."""
    size_gb = (result.size / (1024**3)) if result.size > 0 else 1.5
    m_seasons = _SEASON_RANGE_RE.search(result.title)
    if m_seasons:
        n_seasons = max(1, min(20, int(m_seasons.group(2)) - int(m_seasons.group(1)) + 1))
        return max(0.35, size_gb / (n_seasons * 10.0))

    m_eps = _BATCH_RANGE_RE.search(result.title)
    if m_eps and size_gb > 2.0:
        n_eps = int(m_eps.group(2)) - int(m_eps.group(1)) + 1
        if 2 <= n_eps <= 200:
            return max(0.35, size_gb / float(n_eps))

    if _BATCH_RE.search(result.title) and size_gb > 2.2:
        return max(0.35, size_gb / 10.0)
    return max(0.35, size_gb)


def throughput_score(result: SearchResult) -> float:
    """Estimate playback stability via swarm bandwidth margin vs. per-file bitrate."""
    if result.seeders <= 0:
        return -1.0
    seeders = float(result.seeders)
    leechers = float(max(0, result.leechers))
    contention = seeders / (seeders + 0.6 * leechers)
    reliability = min(1.0, seeders / 8.0)
    eff_seeders = seeders * contention
    est_throughput = reliability * math.log1p(0.25 * eff_seeders) * (min(eff_seeders, 30.0) ** 0.35)
    margin = est_throughput / _effective_file_size_gb(result)
    return margin / (1.0 + 0.35 * margin)


def sort_results(results: list[SearchResult], mode: str = "seeders") -> list[SearchResult]:
    """Sort search results by the given mode without mutating the input list."""
    if mode == "stable":
        return sorted(results, key=lambda r: (throughput_score(r), r.seeders), reverse=True)
    if mode == "title":
        return sorted(results, key=lambda r: (r.title.lower(), r.seeders), reverse=False)
    if mode == "quality":
        return sorted(
            results,
            key=lambda r: (quality_rank(r.quality), r.seeders, r.size),
            reverse=True,
        )
    if mode == "size":
        return sorted(results, key=lambda r: (r.size, r.seeders), reverse=True)
    if mode == "size_asc":
        # Push unknown (0 B) sizes to the end, then sort smallest -> largest (more seeders breaks ties)
        return sorted(results, key=lambda r: (r.size <= 0, r.size, -r.seeders))
    return sorted(results, key=lambda r: (r.seeders, r.size), reverse=True)


def _format_result_label(r: SearchResult, index: int) -> str:
    """Format single result row with compact metadata first so key info never clips."""
    parts = [f"[{r.formatted_size} | S:{r.seeders} L:{r.leechers}]"]
    if r.quality and r.quality.upper() != "UNKNOWN":
        parts.append(f"[{r.quality}]")
    if r.audio_sub:
        parts.append(f"[{r.audio_sub}]")
    parts.append(f"[{r.provider}]")
    parts.append(r.title)
    return f"{index:2d}. " + " ".join(parts)


def _format_result_detail(value: Any) -> str:
    """Full untruncated title and stats for the currently highlighted SearchResult."""
    if not isinstance(value, SearchResult):
        return ""
    audio_part = f" | {value.audio_sub}" if value.audio_sub else ""
    return (
        f"{value.title}\n"
        f"[{value.provider}] {value.formatted_size} | S:{value.seeders} L:{value.leechers} | {value.quality}{audio_part}"
    )


def print_results_table(query: str, results: list[SearchResult]) -> None:
    """Print a clean, script-friendly table of search results (no prompts)."""
    from tream.utils.ui import Table

    console = get_console()
    if not results:
        status(f"no results found for \"{query}\"")
        return

    has_audio = any(r.audio_sub for r in results)
    table = Table(
        title=f"tream :: results for \"{query}\"",
        title_style="bold cyan",
        header_style="bold",
        show_lines=False,
    )
    table.add_column("#", justify="right", style="dim")
    table.add_column("Title", overflow="fold", max_width=80)
    table.add_column("Provider", style="magenta")
    table.add_column("Quality", style="cyan")
    if has_audio:
        table.add_column("Audio", style="yellow")
    table.add_column("Size", justify="right")
    table.add_column("Seeders", justify="right", style="green")
    table.add_column("Leechers", justify="right", style="red")

    for i, r in enumerate(results, start=1):
        row = [str(i), r.title, r.provider, r.quality]
        if has_audio:
            row.append(r.audio_sub or "-")
        row.extend([r.formatted_size, str(r.seeders), str(r.leechers)])
        table.add_row(*row)

    console.print(table)
    console.print("[dim]Pick one with: tream --pick N \"query\" (or add -d to download)[/dim]")


def filter_results_by_flags(
    results: list[SearchResult],
    quality: str | None = None,
    audio: str | None = None,
) -> list[SearchResult]:
    """Optionally narrow search results from CLI quality/audio flags, falling back gracefully."""
    filtered = list(results)

    if quality:
        q_raw = quality.strip().upper()
        if q_raw == "BEST":
            best_rank = max((quality_rank(r.quality) for r in filtered), default=0)
            if best_rank > 0:
                filtered = [r for r in filtered if quality_rank(r.quality) == best_rank]
        else:
            if q_raw in _QUALITY_ALIASES:
                norm = f"{_QUALITY_ALIASES[q_raw]}P"
            else:
                norm = q_raw if q_raw.endswith("P") else f"{q_raw}P"
            matched = [r for r in filtered if r.quality.upper() == norm or quality_rank(r.quality) == quality_rank(norm)]
            if matched:
                filtered = matched
            else:
                status(f"no {norm} results found; showing all qualities")

    if audio:
        a_raw = audio.strip().upper()
        if a_raw == "SUB":
            matched = [r for r in filtered if r.audio_sub in ("SUB", "DUAL")]
        elif a_raw == "DUB":
            matched = [r for r in filtered if r.audio_sub in ("DUB", "DUAL")]
        else:
            matched = [r for r in filtered if r.audio_sub == a_raw]
        if matched:
            filtered = matched
        else:
            status(f"no {a_raw}-tagged results found; showing all releases")

    return filtered


def pick_by_index(results: list[SearchResult], index: int) -> SearchResult:
    """Return the Nth result (1-based). Raises IndexError when out of range."""
    if index < 1 or index > len(results):
        raise IndexError(f"--pick {index} is out of range (1-{len(results)})")
    return results[index - 1]


def _load_picker_prefs() -> dict[str, Any]:
    """Read saved picker preferences from config without failing the UI."""
    try:
        from tream.core.config import load_config

        return dict(load_config().get("search", {}))
    except Exception:
        return {}


def _save_picker_pref(key: str, value: str) -> None:
    """Persist a picker preference quietly without failing the UI."""
    try:
        from tream.core.config import update_config_value

        update_config_value("search", key, value)
    except Exception:
        pass


def interactive_pick_result(
    query: str,
    results: list[SearchResult],
    page_size: int = 10,
    initial_sort: str | None = None,
) -> SearchResult | None:
    """Present an ani-cli style paginated interactive picker with resolution filtering and sorting."""
    if not results:
        return None

    if not sys.stdin.isatty():
        status(
            "no interactive terminal detected. Re-run with --pick N to select a result "
            "(use --list to print results first)."
        )
        return None

    from tream.utils.ui import Choice, select

    prefs = _load_picker_prefs()
    found_qualities = sorted(
        {r.quality.upper() for r in results if r.quality and r.quality.upper() != "UNKNOWN"},
        key=quality_rank,
        reverse=True,
    )
    found_audio = [tag for tag in ("DUAL", "DUB", "SUB", "RAW") if any(r.audio_sub == tag for r in results)]

    saved_q = str(prefs.get("resolution_filter") or "").upper()
    quality_filter: str | None = (
        saved_q if saved_q and saved_q != "ALL" and any(r.quality.upper() == saved_q for r in results) else None
    )

    saved_a = str(prefs.get("audio_filter") or "").upper()
    audio_filter: str | None = (
        saved_a if saved_a and saved_a != "ALL" and any(r.audio_sub == saved_a for r in results) else None
    )

    preferred_sort = initial_sort if initial_sort in SORT_MODES else str(prefs.get("sort") or "")
    sort_mode = preferred_sort if preferred_sort in SORT_MODES else "seeders"
    page_idx = 0
    console = get_console()

    while True:
        ordered = sort_results(results, sort_mode)

        active_list = ordered
        if quality_filter and quality_filter != "ALL":
            active_list = [r for r in active_list if r.quality.upper() == quality_filter]
        if audio_filter and audio_filter != "ALL":
            active_list = [r for r in active_list if r.audio_sub == audio_filter]

        if not active_list:
            quality_filter = "ALL"
            audio_filter = "ALL"
            active_list = ordered

        total_pages = max(1, math.ceil(len(active_list) / page_size))
        page_idx = max(0, min(page_idx, total_pages - 1))

        start_idx = page_idx * page_size
        end_idx = min(start_idx + page_size, len(active_list))
        current_page_items = active_list[start_idx:end_idx]

        console.clear()
        console.print(f"[bold cyan]tream[/bold cyan] :: results for [bold white]\"{query}\"[/bold white]")
        filter_display = quality_filter or "ALL"
        audio_display = audio_filter or "ALL"
        audio_status = f" | Audio: [{audio_display}]" if found_audio else ""
        console.print(
            f"[dim]Page {page_idx + 1} of {total_pages} ({len(active_list)} torrents) | "
            f"Resolution: [{filter_display}]{audio_status} | Sort: [{SORT_MODES[sort_mode]}][/dim]\n"
        )

        choices: list[Any] = []
        for i, r in enumerate(current_page_items, start=start_idx + 1):
            choices.append(Choice(title=_format_result_label(r, i), value=r))

        choices.append(Choice(title="---", value="__DIVIDER__", disabled=True))

        if page_idx + 1 < total_pages:
            choices.append(
                Choice(
                    title=f"  [>> Next Page ({page_idx + 2}/{total_pages})]",
                    value="__NEXT__",
                    quick_pick=False,
                )
            )

        if page_idx > 0:
            choices.append(
                Choice(
                    title=f"  [<< Previous Page ({page_idx}/{total_pages})]",
                    value="__PREV__",
                    quick_pick=False,
                )
            )

        if len(found_qualities) > 1:
            choices.append(
                Choice(
                    title=f"  [Filter Resolution: currently '{filter_display}']",
                    value="__FILTER_QUALITY__",
                    quick_pick=False,
                )
            )

        if len(found_audio) > 1 or (found_audio and len({r.audio_sub for r in results}) > 1):
            choices.append(
                Choice(
                    title=f"  [Filter Sub/Dub: currently '{audio_display}']",
                    value="__FILTER_AUDIO__",
                    quick_pick=False,
                )
            )

        choices.append(
            Choice(
                title=f"  [Sort: {SORT_MODES[sort_mode]}]",
                value="__SORT__",
                quick_pick=False,
            )
        )

        choices.append(Choice(title="  [Cancel / Exit]", value=None, quick_pick=False))

        full_pool = (
            [Choice(title=_format_result_label(r, i), value=r) for i, r in enumerate(active_list, start=1)]
            if len(active_list) > len(current_page_items)
            else None
        )

        try:
            selection = select(
                "Select result to stream:",
                choices=choices,
                use_indicator=True,
                detail_getter=_format_result_detail,
                filter_choices=full_pool,
            )
        except (KeyboardInterrupt, EOFError):
            console.clear()
            return None

        if selection is None:
            console.clear()
            return None

        if selection == "__NEXT__":
            page_idx += 1
            continue

        if selection == "__PREV__":
            page_idx -= 1
            continue

        if selection == "__FILTER_QUALITY__":
            q_choices = [Choice(title="Show All Resolutions", value="ALL")]
            for q in found_qualities:
                count = sum(1 for r in results if r.quality.upper() == q)
                q_choices.append(Choice(title=f"{q} ({count} torrents)", value=q))
            q_choices.append(Choice(title="[Back]", value="__BACK__"))

            try:
                new_q = select("Select resolution:", choices=q_choices)
            except (KeyboardInterrupt, EOFError):
                new_q = "__BACK__"

            if new_q and new_q != "__BACK__":
                quality_filter = new_q
                _save_picker_pref("resolution_filter", new_q)
                page_idx = 0
            continue

        if selection == "__FILTER_AUDIO__":
            a_choices = [Choice(title="Show All (Sub / Dub / Dual)", value="ALL")]
            for tag in found_audio:
                count = sum(1 for r in results if r.audio_sub == tag)
                a_choices.append(Choice(title=f"{tag} ({count} torrents)", value=tag))
            a_choices.append(Choice(title="[Back]", value="__BACK__"))

            try:
                new_a = select("Select Sub / Dub filter:", choices=a_choices)
            except (KeyboardInterrupt, EOFError):
                new_a = "__BACK__"

            if new_a and new_a != "__BACK__":
                audio_filter = new_a
                _save_picker_pref("audio_filter", new_a)
                page_idx = 0
            continue

        if selection == "__SORT__":
            s_choices = [
                Choice(title=label, value=mode) for mode, label in SORT_MODES.items()
            ]
            s_choices.append(Choice(title="[Back]", value="__BACK__"))

            try:
                new_sort = select("Sort results by:", choices=s_choices)
            except (KeyboardInterrupt, EOFError):
                new_sort = "__BACK__"

            if new_sort and new_sort != "__BACK__":
                sort_mode = new_sort
                _save_picker_pref("sort", new_sort)
                page_idx = 0
            continue

        if isinstance(selection, SearchResult):
            console.clear()
            return selection
