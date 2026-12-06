from dataclasses import dataclass
import json
from pathlib import Path
import re
import tempfile
from typing import Any
import uuid
from tream.core.config import get_resume_path
from tream.utils.cache import format_bytes

VIDEO_EXTENSIONS = {".mkv", ".mp4", ".avi", ".webm", ".mov", ".m4v", ".ts", ".flv"}
_SAMPLE_RE = re.compile(r"(?:^|[._/\- ])sample(?:[._ \-]|$)", re.IGNORECASE)

# Episode marker regexes in descending order of specificity
_PATTERNS = [
    # S01E02 or s1e2
    re.compile(r"[sS]([0-9]{1,2})[eE]([0-9]{1,3})"),
    # 1x02 or 01x02
    re.compile(r"\b([0-9]{1,2})x([0-9]{1,3})\b"),
    # Season 1 Episode 2
    re.compile(r"\b[sS]eason\s*([0-9]{1,2})\b.*?\b(?:[eE]pisode|[eE]p)\s*\.?\s*([0-9]{1,3})\b", re.IGNORECASE),
    # Standalone Episode 02 or Ep 02 (default Season 1)
    re.compile(r"\b(?:[eE]pisode|[eE]p)\s*\.?\s*([0-9]{1,3})\b", re.IGNORECASE),
    # Standalone E02
    re.compile(r"\b[eE]([0-9]{2,3})\b"),
    # Anime release format: Title - 02 (1080p) or [Group] Title - 05v2 [1080p].mkv
    re.compile(r"(?:^|\s+)-\s+([0-9]{1,3})(?:[vV][0-9]+)?(?:\s+|\[|\(|$)"),
]


@dataclass
class EpisodeInfo:
    file_id: int
    path: str
    season: int
    episode: int
    size: int
    title: str

    @property
    def display_name(self) -> str:
        size_str = format_bytes(self.size) if self.size > 0 else ""
        size_part = f" ({size_str})" if size_str else ""
        return f"S{self.season:02d}E{self.episode:02d} - {self.title}{size_part}"


def parse_episode(filename: str, file_id: int = 0, size: int = 0) -> EpisodeInfo | None:
    """Parse episode markers (S01E01, 1x01, Episode 1, Ep01, etc.) from filename."""
    path_obj = Path(filename)
    if path_obj.suffix.lower() not in VIDEO_EXTENSIONS:
        return None

    name_without_ext = path_obj.stem
    season = 1
    episode = 1
    matched = False

    for idx, pattern in enumerate(_PATTERNS):
        match = pattern.search(name_without_ext)
        if not match:
            continue
        if idx < 3:
            season = int(match.group(1))
            episode = int(match.group(2))
        else:
            season = 1
            episode = int(match.group(1))
        matched = True
        break

    if not matched:
        return None

    # Derive clean title from filename
    clean_title = re.sub(r"\[[^\]]+\]|\([^\)]+\)", "", name_without_ext)
    clean_title = clean_title.replace(".", " ").replace("_", " ").strip()

    return EpisodeInfo(
        file_id=file_id,
        path=filename,
        season=season,
        episode=episode,
        size=size,
        title=clean_title,
    )


def group_and_sort_episodes(file_stats: list[dict[str, Any]]) -> dict[int, list[EpisodeInfo]]:
    """Group video files by season and sort by episode number."""
    seasons: dict[int, list[EpisodeInfo]] = {}
    video_files_fallback: list[EpisodeInfo] = []

    raw_videos: list[dict[str, Any]] = [
        f
        for f in file_stats
        if Path(str(f.get("path") or f.get("Path") or "")).suffix.lower() in VIDEO_EXTENSIONS
    ]
    non_sample = [
        f for f in raw_videos if not _SAMPLE_RE.search(Path(str(f.get("path") or f.get("Path") or "")).stem)
    ]
    candidate_videos = non_sample if non_sample else raw_videos

    for file_stat in candidate_videos:
        path = file_stat.get("path") or file_stat.get("Path") or ""
        file_id = int(file_stat.get("id", file_stat.get("Id", 0)))
        size = int(file_stat.get("length", file_stat.get("Length", 0)))

        ep = parse_episode(path, file_id=file_id, size=size)
        if ep:
            seasons.setdefault(ep.season, []).append(ep)
        else:
            # Keep as fallback if regex didn't catch specific format
            stem = Path(path).stem
            video_files_fallback.append(
                EpisodeInfo(
                    file_id=file_id,
                    path=path,
                    season=1,
                    episode=0,
                    size=size,
                    title=stem,
                )
            )

    # If no files matched regex, assign sequential episode numbers
    if not seasons and video_files_fallback:
        video_files_fallback.sort(key=lambda x: x.path)
        for idx, item in enumerate(video_files_fallback, start=1):
            item.episode = idx
        seasons[1] = video_files_fallback

    # Sort each season by episode number
    for s_num in seasons:
        seasons[s_num].sort(key=lambda x: (x.episode, x.path))

    return seasons


def find_episode(
    seasons: dict[int, list[EpisodeInfo]],
    season: int | None,
    episode: int,
) -> EpisodeInfo | None:
    """Locate an episode by number, optionally restricted to a specific season."""
    if season is not None:
        for ep in seasons.get(season, []):
            if ep.episode == episode:
                return ep
        return None

    for season_num in sorted(seasons):
        for ep in seasons[season_num]:
            if ep.episode == episode:
                return ep
    return None


def build_season_playlist(
    episodes: list[EpisodeInfo],
    start_index: int,
    base_stream_url_getter: Any,
) -> Path:
    """Build a temporary M3U playlist starting from the selected episode for auto-advance."""
    sub_list = episodes[start_index:]
    playlist_path = Path(tempfile.gettempdir()) / f"tream_season_{uuid.uuid4().hex[:8]}.m3u"

    lines = ["#EXTM3U"]
    for ep in sub_list:
        url = base_stream_url_getter(ep.file_id, Path(ep.path).name)
        lines.append(f"#EXTINF:-1,{ep.display_name}")
        lines.append(url)

    playlist_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return playlist_path


def load_resume_data() -> dict[str, Any]:
    """Load resume dictionary from ~/.config/tream/resume.json."""
    path = get_resume_path()
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def normalize_series_title(title: str) -> str:
    """Normalize a release title down to a show key for cross-torrent resume matching."""
    cleaned = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", title)
    cleaned = re.sub(
        r"\b(?:s\d{1,2}e\d{1,3}|s\d{1,2}|\d{1,2}x\d{1,3}|episode\s*\d+|ep\.?\s*\d+|batch|complete)\b|\s+-\s+\d{1,3}(?:v\d+)?\b",
        " ",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\b(?:2160p|1080p|720p|480p|x26[45]|h\.?26[45]|hevc|web-?dl|bluray|dual|dub|sub)\b", " ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"[^a-z0-9]+", " ", cleaned.lower()).strip()
    return cleaned


def save_resume_position(
    infohash: str,
    season: int,
    episode: int,
    file_id: int,
    timestamp: float,
    title: str = "",
    duration: float = 0.0,
) -> None:
    """Save the last watched episode and playback position for a series."""
    path = get_resume_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    data = load_resume_data()

    key = infohash.lower()
    data.pop(key, None)
    data[key] = {
        "season": season,
        "episode": episode,
        "file_id": file_id,
        "timestamp": timestamp,
        "duration": duration,
        "title": title,
        "norm_title": normalize_series_title(title) if title else "",
    }
    if len(data) > 200:
        # Trim oldest entries while preserving insertion order
        trimmed = dict(list(data.items())[-200:])
        data = trimmed

    try:
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception:
        pass


def get_resume_position(infohash: str) -> dict[str, Any] | None:
    """Retrieve saved resume state for a torrent infohash."""
    data = load_resume_data()
    return data.get(infohash.lower())


def get_resume_by_title(title: str) -> dict[str, Any] | None:
    """Fallback lookup matching normalized show title across different weekly torrents."""
    target = normalize_series_title(title)
    if not target:
        return None
    data = load_resume_data()
    for state in reversed(list(data.values())):
        norm = state.get("norm_title") or normalize_series_title(str(state.get("title", "")))
        if norm and norm == target:
            return state
    return None
