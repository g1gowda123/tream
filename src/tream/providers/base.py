from abc import ABC, abstractmethod
from dataclasses import dataclass
import re
from tream.utils.cache import format_bytes
from tream.utils.magnet import normalize_infohash

_QUALITY_REGEX = re.compile(r"\b(2160p|4k|1080p|720p|480p|bdrip|brrip|web-?dl|webrip|hdr)\b", re.IGNORECASE)

_DUAL_AUDIO_RE = re.compile(
    r"\b(?:dual[- .]?audio|multi[- .]?audio|dual)\b|\b(?:jpn|jap|ja)[.+_-]?(?:eng|en)\b",
    re.IGNORECASE,
)
_DUB_RE = re.compile(
    r"\b(?:eng(?:lish)?[- .]?dub(?:bed)?|dubbed|dub)\b",
    re.IGNORECASE,
)
_SUB_RE = re.compile(
    r"\b(?:multi[- .]?subs?|e[- .]?subs?|eng(?:lish)?[- .]?subs?(?:bed)?|softsubs?|hardsubs?|subbed|sub)\b"
    r"|\b(?:subsplease|erai-raws|horriblesubs|asw|ember|judas|yameii|toonshub)\b",
    re.IGNORECASE,
)
_RAW_RE = re.compile(r"(?<!erai-)\braws?\b", re.IGNORECASE)


def extract_quality(text: str) -> str:
    """Extract resolution or quality tag from title string."""
    matches = _QUALITY_REGEX.findall(text)
    if matches:
        return matches[0].upper()
    return "Unknown"


def extract_audio_sub(text: str, category: str = "") -> str:
    """Extract release audio/subtitle tag (DUAL, DUB, SUB, RAW, or empty)."""
    if _DUAL_AUDIO_RE.search(text):
        return "DUAL"
    if _DUB_RE.search(text):
        return "DUB"
    if _SUB_RE.search(text):
        return "SUB"

    cat = (category or "").lower()
    if "raw" in cat or _RAW_RE.search(text):
        return "RAW"
    if "english-translated" in cat or "non-english-translated" in cat:
        return "SUB"
    return ""


@dataclass
class SearchResult:
    title: str
    magnet: str
    infohash: str
    size: int
    seeders: int
    leechers: int
    provider: str
    quality: str
    category: str
    audio_sub: str = ""

    def __post_init__(self) -> None:
        if self.infohash:
            try:
                self.infohash = normalize_infohash(self.infohash)
            except ValueError:
                pass
        if not self.quality or self.quality.lower() == "unknown":
            self.quality = extract_quality(self.title)
        else:
            self.quality = self.quality.upper()
        if not self.audio_sub:
            self.audio_sub = extract_audio_sub(self.title, self.category)
        else:
            self.audio_sub = self.audio_sub.upper()

    @property
    def formatted_size(self) -> str:
        return format_bytes(self.size)


class SearchProvider(ABC):
    name: str = "base"
    last_error: str | None = None

    @abstractmethod
    async def search(self, query: str) -> list[SearchResult]:
        """Perform search query and return normalized search results."""
        raise NotImplementedError
