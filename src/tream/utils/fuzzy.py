from difflib import SequenceMatcher
import re
from typing import Callable, TypeVar

try:
    from rapidfuzz import fuzz as _fuzz  # type: ignore[import-not-found]
except ImportError:
    _fuzz = None

T = TypeVar("T")
_TOKEN_RE = re.compile(r"\w+")


def _pure_fuzzy_score(q: str, c: str) -> float:
    """Stdlib fallback scorer when rapidfuzz is not installed."""
    base = SequenceMatcher(None, q, c).ratio() * 100.0

    # Partial window match (mirrors fuzz.WRatio partial scoring for longer titles)
    partial = 0.0
    if len(q) < len(c):
        win = len(q) + 2
        for i in range(0, len(c) - len(q) + 1):
            score = SequenceMatcher(None, q, c[i : i + win]).ratio() * 100.0
            if score > partial:
                partial = score

    # Token overlap score (mirrors fuzz.token_set_ratio)
    q_tokens = set(_TOKEN_RE.findall(q))
    c_tokens = set(_TOKEN_RE.findall(c))
    token_score = 0.0
    if q_tokens and c_tokens:
        shared = sorted(q_tokens & c_tokens)
        if shared:
            s_shared = " ".join(shared)
            s_q = " ".join(shared + sorted(q_tokens - c_tokens))
            s_c = " ".join(shared + sorted(c_tokens - q_tokens))
            token_score = max(
                SequenceMatcher(None, s_shared, s_q).ratio(),
                SequenceMatcher(None, s_shared, s_c).ratio(),
                SequenceMatcher(None, s_q, s_c).ratio(),
            ) * 100.0

    return max(base, partial * 0.9, token_score)


def fuzzy_score(query: str, candidate: str) -> float:
    """Compute fuzzy match score (0.0 to 100.0) between query and candidate string."""
    q = query.strip().lower()
    c = candidate.strip().lower()
    if not q or not c:
        return 0.0

    # Direct substring matches get an instant high score
    if q in c:
        return 95.0 + (5.0 * (len(q) / max(len(c), 1)))

    if _fuzz is not None:
        token_score = float(_fuzz.token_set_ratio(q, c))
        w_score = float(_fuzz.WRatio(q, c))
        return max(token_score, w_score)

    return _pure_fuzzy_score(q, c)


def fuzzy_filter(
    query: str,
    items: list[T],
    key: Callable[[T], str] | None = None,
    score_cutoff: float = 50.0,
) -> list[tuple[T, float]]:
    """Filter and rank items against a query using fuzzy matching."""
    if not query.strip():
        return [(item, 100.0) for item in items]

    scorer = key if key is not None else lambda x: str(x)
    scored: list[tuple[T, float]] = []

    for item in items:
        text = scorer(item)
        score = fuzzy_score(query, text)
        if score >= score_cutoff:
            scored.append((item, score))

    scored.sort(key=lambda pair: pair[1], reverse=True)
    return scored
