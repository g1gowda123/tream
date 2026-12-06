import gzip
from pathlib import Path
import re
import tempfile
from typing import Any
from urllib.parse import quote
import httpx
from tream.core.config import load_config
from tream.utils.logging import get_logger

_LANG_TO_ISO3: dict[str, str] = {
    "en": "eng",
    "es": "spa",
    "fr": "fre",
    "de": "ger",
    "it": "ita",
    "pt": "por",
    "ru": "rus",
    "ja": "jpn",
    "ko": "kor",
    "zh": "chi",
    "ar": "ara",
    "hi": "hin",
    "nl": "dut",
    "pl": "pol",
    "tr": "tur",
}

_EP_MARKER_RE = re.compile(r"\b(?:s(\d{1,2})e(\d{1,3})|(\d{1,2})x(\d{1,3}))\b", re.IGNORECASE)
_NOISE_CUT_RE = re.compile(
    r"\b(?:2160p|1080p|720p|480p|4k|uhd|web[- ]?dl|webrip|bluray|bdrip|brrip|hdtv|"
    r"x264|x265|h\.?264|h\.?265|hevc|av1|aac\d*(?:\.\d+)?|ddp?\d*(?:\.\d+)?|"
    r"ac3|flac|repack|dual[- ]?audio|dual|multi[- ]?subs?|cr)\b",
    re.IGNORECASE,
)


def clean_subtitle_query(title: str) -> tuple[str, int | None, int | None]:
    """Strip release/codec tags and extract (clean_query, season, episode)."""
    cleaned = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", title)
    cleaned = cleaned.replace(".", " ").replace("_", " ")

    season: int | None = None
    episode: int | None = None
    ep_match = _EP_MARKER_RE.search(cleaned)
    if ep_match:
        if ep_match.group(1) and ep_match.group(2):
            season = int(ep_match.group(1))
            episode = int(ep_match.group(2))
        elif ep_match.group(3) and ep_match.group(4):
            season = int(ep_match.group(3))
            episode = int(ep_match.group(4))
        cleaned = cleaned[: ep_match.start()]

    noise_match = _NOISE_CUT_RE.search(cleaned)
    if noise_match:
        cleaned = cleaned[: noise_match.start()]

    cleaned = re.sub(r"\s*-\s*$", "", cleaned)
    cleaned = " ".join(cleaned.split()).strip()
    return cleaned or title.strip(), season, episode


def _to_iso3(lang: str) -> str:
    code = lang.strip().lower().split("-")[0]
    if len(code) == 3:
        return code
    return _LANG_TO_ISO3.get(code, "eng")


def _fetch_from_opensubtitles_rest(
    title: str,
    lang: str,
    season: int | None,
    episode: int | None,
    logger: Any,
) -> Path | None:
    clean_query, parsed_s, parsed_e = clean_subtitle_query(title)
    s_num = season if season is not None else parsed_s
    e_num = episode if episode is not None else parsed_e
    lang3 = _to_iso3(lang)

    parts = ["https://rest.opensubtitles.org/search"]
    if e_num is not None:
        parts.append(f"episode-{e_num}")
    parts.append(f"query-{quote(clean_query.lower())}")
    if s_num is not None:
        parts.append(f"season-{s_num}")
    parts.append(f"sublanguageid-{lang3}")
    search_url = "/".join(parts)

    headers = {"User-Agent": "TemporaryUserAgent", "Accept": "application/json"}
    try:
        with httpx.Client(timeout=3.5, headers=headers, follow_redirects=True) as client:
            resp = client.get(search_url)
            if resp.status_code != 200:
                return None
            items = resp.json()
            if not isinstance(items, list) or not items:
                return None

            valid = [
                it
                for it in items
                if isinstance(it, dict) and it.get("SubDownloadLink")
            ]
            if not valid:
                return None

            valid.sort(key=lambda it: int(it.get("SubDownloadsCnt") or 0), reverse=True)
            best = valid[0]
            dl_link = str(best["SubDownloadLink"])
            fmt = str(best.get("SubFormat") or "srt").lower()
            if fmt == "ssa":
                ext = "ass"
            elif fmt in ("srt", "ass", "vtt"):
                ext = fmt
            else:
                ext = "srt"

            dl_resp = client.get(dl_link)
            if dl_resp.status_code != 200 or not dl_resp.content:
                return None

            content = dl_resp.content
            if content[:2] == b"\x1f\x8b":
                content = gzip.decompress(content)

            sub_dir = Path(tempfile.gettempdir()) / "tream_subs"
            sub_dir.mkdir(parents=True, exist_ok=True)
            sub_id = str(best.get("IDSubtitleFile") or "sub")
            sub_file = sub_dir / f"tream_{sub_id}.{ext}"
            sub_file.write_bytes(content)
            return sub_file
    except Exception as err:
        logger.debug("OpenSubtitles legacy REST fetch skipped: %s", err)
        return None


def fetch_subtitles(
    title: str,
    languages: list[str] | None = None,
    config: dict[str, Any] | None = None,
    season: int | None = None,
    episode: int | None = None,
) -> Path | None:
    """Attempt to fetch subtitles via subliminal, OpenSubtitles REST, or API key v1."""
    cfg = config if config is not None else load_config()
    sub_cfg = cfg.get("subtitles", {})
    if not sub_cfg.get("enabled", True):
        return None

    target_languages = languages or sub_cfg.get("languages", ["en"])
    logger = get_logger()
    logger.debug("Attempting subtitle search for %r in languages %s", title, target_languages)

    # 1. Try subliminal if installed
    try:
        from babelfish import Language  # type: ignore
        from subliminal import Video, download_best_subtitles, save_subtitles  # type: ignore

        video = Video.fromname(title)
        langs = {Language.fromietf(l) for l in target_languages}
        best_subs = download_best_subtitles([video], langs)
        if best_subs.get(video):
            temp_dir = Path(tempfile.gettempdir()) / "tream_subs"
            temp_dir.mkdir(parents=True, exist_ok=True)
            saved = save_subtitles(video, best_subs[video], directory=str(temp_dir))
            if saved:
                sub_path = Path(saved[0].path if hasattr(saved[0], "path") else str(saved[0]))
                if sub_path.exists():
                    return sub_path
    except Exception as err:
        logger.debug("Subliminal subtitle fetch skipped: %s", err)

    # 2. Try OpenSubtitles legacy REST API (works without an API key)
    lang_code = target_languages[0] if target_languages else "en"
    rest_sub = _fetch_from_opensubtitles_rest(title, lang_code, season, episode, logger)
    if rest_sub is not None:
        return rest_sub

    # 3. Optional OpenSubtitles v1 API if user configured an API key
    api_key = str(sub_cfg.get("opensubtitles_api_key") or "").strip()
    if not api_key:
        return None

    try:
        clean_query, parsed_s, parsed_e = clean_subtitle_query(title)
        headers = {"User-Agent": "tream v1.0", "Accept": "application/json", "Api-Key": api_key}
        params: dict[str, Any] = {"query": clean_query, "languages": lang_code}
        if (season or parsed_s) and (episode or parsed_e):
            params["season_number"] = season or parsed_s
            params["episode_number"] = episode or parsed_e

        with httpx.Client(timeout=5.0, headers=headers, follow_redirects=True) as client:
            resp = client.get("https://api.opensubtitles.com/api/v1/subtitles", params=params)
            if resp.status_code == 200:
                items = resp.json().get("data", [])
                if items:
                    files = items[0].get("attributes", {}).get("files", [])
                    if files:
                        file_id = files[0].get("file_id")
                        dl_resp = client.post(
                            "https://api.opensubtitles.com/api/v1/download",
                            json={"file_id": file_id},
                            headers=headers,
                        )
                        if dl_resp.status_code == 200:
                            dl_link = dl_resp.json().get("link")
                            if dl_link:
                                sub_content = client.get(dl_link).content
                                sub_dir = Path(tempfile.gettempdir()) / "tream_subs"
                                sub_dir.mkdir(parents=True, exist_ok=True)
                                sub_file = sub_dir / f"tream_{file_id}.srt"
                                sub_file.write_bytes(sub_content)
                                return sub_file
    except Exception as err:
        logger.debug("OpenSubtitles v1 API skipped: %s", err)

    return None
