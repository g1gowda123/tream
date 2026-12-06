import httpx
from tream.providers.base import SearchProvider, SearchResult
from tream.utils.magnet import build_magnet

_DEFAULT_API_URL = "https://movies-api.accel.li/api/v2/list_movies.json"
_FALLBACK_API_URLS = [
    "https://yts.pw/api/v2/list_movies.json",
    "https://yts.lt/api/v2/list_movies.json",
    "https://yts.bz/api/v2/list_movies.json",
]


class YTSProvider(SearchProvider):
    name: str = "yts"

    def __init__(self, api_url: str = _DEFAULT_API_URL, timeout: float = 8.0) -> None:
        self.api_url = api_url
        self.timeout = timeout

    async def search(self, query: str) -> list[SearchResult]:
        self.last_error = None
        params = {"query_term": query, "limit": 20}
        headers = {"User-Agent": "Mozilla/5.0 tream/1.0"}

        urls = [self.api_url]
        if self.api_url == _DEFAULT_API_URL:
            urls.extend(u for u in _FALLBACK_API_URLS if u != self.api_url)

        data = None
        last_err: str | None = None
        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True) as client:
            for url in urls:
                try:
                    resp = await client.get(url, params=params, headers=headers)
                    if resp.status_code != 200:
                        last_err = f"HTTP {resp.status_code}"
                        continue
                    parsed = resp.json()
                    if isinstance(parsed, dict) and "data" in parsed:
                        data = parsed
                        last_err = None
                        break
                    last_err = "unexpected JSON payload"
                except Exception as err:
                    last_err = str(err) or type(err).__name__
                    continue

        if not data:
            self.last_error = last_err or "all mirrors failed"
            return []

        movies = data.get("data", {}).get("movies") or []
        if not movies:
            return []

        results: list[SearchResult] = []
        for movie in movies:
            title = movie.get("title_long") or movie.get("title") or "Unknown"
            torrents = movie.get("torrents", [])
            for tor in torrents:
                infohash = tor.get("hash", "")
                if not infohash:
                    continue
                quality = tor.get("quality", "Unknown")
                tor_type = tor.get("type", "")
                full_title = f"{title} [{quality}] {tor_type}".strip()
                size = tor.get("size_bytes", 0)
                seeds = tor.get("seeds", 0)
                peers = tor.get("peers", 0)
                magnet = build_magnet(infohash, full_title)

                results.append(
                    SearchResult(
                        title=full_title,
                        magnet=magnet,
                        infohash=infohash,
                        size=size,
                        seeders=seeds,
                        leechers=peers,
                        provider=self.name,
                        quality=quality,
                        category="Movies",
                    )
                )

        return results
