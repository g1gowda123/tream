import httpx
from tream.providers.base import SearchProvider, SearchResult, extract_quality
from tream.utils.magnet import build_magnet, parse_magnet

_DEFAULT_API_URL = "https://api.knaben.org/v1"


class KnabenProvider(SearchProvider):
    name: str = "knaben"

    def __init__(self, api_url: str = _DEFAULT_API_URL, timeout: float = 8.0) -> None:
        self.api_url = api_url
        self.timeout = timeout

    async def search(self, query: str) -> list[SearchResult]:
        self.last_error = None
        payload = {
            "query": query,
            "order_by": "seeders",
            "size": 30,
            "hide_unsafe": True,
        }
        headers = {"User-Agent": "Mozilla/5.0 tream/1.0", "Content-Type": "application/json"}

        try:
            async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True) as client:
                resp = await client.post(self.api_url, json=payload, headers=headers)
                if resp.status_code != 200:
                    self.last_error = f"HTTP {resp.status_code}"
                    return []
                data = resp.json()
        except Exception as err:
            self.last_error = str(err) or type(err).__name__
            return []

        hits = data.get("hits", [])
        if not isinstance(hits, list):
            return []

        results: list[SearchResult] = []
        for hit in hits:
            if not isinstance(hit, dict):
                continue
            title = str(hit.get("title") or "").strip()
            if not title:
                continue

            magnet = str(hit.get("magnetUrl") or "").strip()
            infohash = str(hit.get("hash") or "").strip().lower()
            if magnet and not infohash:
                try:
                    infohash = parse_magnet(magnet).infohash
                except Exception:
                    infohash = ""
            if not infohash:
                continue
            if not magnet:
                magnet = build_magnet(infohash, title)

            raw_seeders = hit.get("liveSeeders") if hit.get("liveSeeders") is not None else hit.get("seeders", 0)
            raw_leechers = hit.get("livePeers") if hit.get("livePeers") is not None else hit.get("peers", 0)
            try:
                seeders = int(raw_seeders or 0)
            except (ValueError, TypeError):
                seeders = 0
            try:
                leechers = int(raw_leechers or 0)
            except (ValueError, TypeError):
                leechers = 0
            try:
                size = int(hit.get("bytes") or 0)
            except (ValueError, TypeError):
                size = 0

            category = str(hit.get("category") or "Other")
            results.append(
                SearchResult(
                    title=title,
                    magnet=magnet,
                    infohash=infohash,
                    size=size,
                    seeders=seeders,
                    leechers=leechers,
                    provider=self.name,
                    quality=extract_quality(title),
                    category=category,
                )
            )

        return results
