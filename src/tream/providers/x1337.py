import asyncio
from html.parser import HTMLParser
import re
from urllib.parse import quote_plus
import httpx
from tream.providers.base import SearchProvider, SearchResult, extract_quality
from tream.utils.cache import parse_buffer_size
from tream.utils.magnet import parse_magnet

_DEFAULT_DOMAIN = "https://1337x.to"
_FALLBACK_DOMAINS = ["https://1337x.st", "https://1337x.ws", "https://1337x.eu"]


class _DetailPageParser(HTMLParser):
    """Extract magnet link or infohash text from a 1337x torrent detail page."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.magnet: str = ""
        self.infohash_text: str = ""
        self._in_infohash: int = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "a" and not self.magnet:
            href = attr_map.get("href") or ""
            if href.startswith("magnet:?"):
                self.magnet = href
        if tag in ("div", "span"):
            classes = (attr_map.get("class") or "").split()
            if "infohash-box" in classes or "infohash" in classes:
                self._in_infohash += 1
        elif self._in_infohash > 0 and tag in ("div", "span"):
            self._in_infohash += 1

    def handle_endtag(self, tag: str) -> None:
        if self._in_infohash > 0 and tag in ("div", "span"):
            self._in_infohash -= 1

    def handle_data(self, data: str) -> None:
        if self._in_infohash > 0 and not self.magnet:
            self.infohash_text += data


class _SearchTableParser(HTMLParser):
    """Extract torrent rows from the 1337x search results table."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[dict] = []
        self._table_depth: int = 0
        self._in_tr: bool = False
        self._in_td: bool = False
        self._td_texts: list[str] = []
        self._cur_td_text: list[str] = []
        self._cur_href: str = ""
        self._cur_title_parts: list[str] = []
        self._in_torrent_a: bool = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "table":
            classes = (attr_map.get("class") or "").split()
            if self._table_depth > 0:
                self._table_depth += 1
            elif "table-list" in classes:
                self._table_depth = 1
            return

        if self._table_depth == 0:
            return

        if tag == "tr":
            self._in_tr = True
            self._td_texts = []
            self._cur_href = ""
            self._cur_title_parts = []
        elif tag == "td" and self._in_tr:
            self._in_td = True
            self._cur_td_text = []
        elif tag == "a" and self._in_td and len(self._td_texts) == 0 and not self._cur_href:
            href = attr_map.get("href") or ""
            if href.startswith("/torrent/"):
                self._cur_href = href
                self._in_torrent_a = True

    def handle_endtag(self, tag: str) -> None:
        if self._table_depth == 0:
            return
        if tag == "table":
            self._table_depth -= 1
            return
        if tag == "a" and self._in_torrent_a:
            self._in_torrent_a = False
        elif tag == "td" and self._in_td:
            self._td_texts.append("".join(self._cur_td_text).strip())
            self._in_td = False
        elif tag == "tr" and self._in_tr:
            self._in_tr = False
            if len(self._td_texts) >= 5 and self._cur_href:
                self.rows.append(
                    {
                        "title": "".join(self._cur_title_parts).strip(),
                        "href": self._cur_href,
                        "cols": self._td_texts,
                    }
                )

    def handle_data(self, data: str) -> None:
        if self._in_td:
            self._cur_td_text.append(data)
            if self._in_torrent_a:
                self._cur_title_parts.append(data)


class X1337Provider(SearchProvider):
    name: str = "1337x"

    def __init__(self, base_url: str = _DEFAULT_DOMAIN, timeout: float = 10.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    async def _fetch_magnet(self, client: httpx.AsyncClient, detail_url: str) -> tuple[str, str]:
        """Fetch detail page to extract magnet URI and infohash."""
        try:
            resp = await client.get(detail_url)
            if resp.status_code != 200:
                return "", ""
            parser = _DetailPageParser()
            parser.feed(resp.text)
            parser.close()
            if parser.magnet:
                info = parse_magnet(parser.magnet)
                return parser.magnet, info.infohash
            ih = parser.infohash_text.strip().lower()
            if ih:
                return "", ih
        except Exception:
            pass
        return "", ""

    async def search(self, query: str) -> list[SearchResult]:
        self.last_error = None
        search_path = f"/search/{quote_plus(query)}/1/"
        headers = {
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:124.0) Gecko/20100101 Firefox/124.0",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        }

        domains = [self.base_url] + [d for d in _FALLBACK_DOMAINS if d != self.base_url]
        html = ""
        active_domain = self.base_url
        got_ok_response = False
        last_err: str | None = None

        async with httpx.AsyncClient(timeout=self.timeout, headers=headers, follow_redirects=True) as client:
            for domain in domains:
                try:
                    resp = await client.get(f"{domain}{search_path}")
                    if resp.status_code == 200:
                        body_lower = resp.text.lower()
                        if "table-list" in body_lower:
                            got_ok_response = True
                            html = resp.text
                            active_domain = domain
                            break
                        if "no results were returned" in body_lower:
                            got_ok_response = True
                            break
                        last_err = "blocked or unexpected HTML"
                    else:
                        last_err = f"HTTP {resp.status_code}"
                except Exception as err:
                    last_err = str(err) or type(err).__name__
                    continue

            if not html:
                if not got_ok_response:
                    self.last_error = last_err or "all mirrors failed"
                return []

            parser = _SearchTableParser()
            parser.feed(html)
            parser.close()
            if not parser.rows:
                return []

            extracted: list[dict] = []
            for row in parser.rows:
                cols = row["cols"]
                try:
                    seeders = int(cols[1].replace(",", ""))
                except (ValueError, TypeError):
                    seeders = 0

                try:
                    leechers = int(cols[2].replace(",", ""))
                except (ValueError, TypeError):
                    leechers = 0

                size_text = cols[4] if len(cols) > 4 else ""
                size = 0
                if size_text:
                    size_match = re.search(r"([0-9]+(?:\.[0-9]+)?\s*[a-zA-Z]+)", size_text)
                    if size_match:
                        try:
                            size = parse_buffer_size(size_match.group(1))
                        except ValueError:
                            size = 0

                extracted.append(
                    {
                        "title": row["title"],
                        "detail_url": f"{active_domain}{row['href']}",
                        "seeders": seeders,
                        "leechers": leechers,
                        "size": size,
                    }
                )

            # Limit detail page fetches to top 15 to stay fast
            candidates = extracted[:15]
            sem = asyncio.Semaphore(5)

            async def resolve_item(item: dict) -> SearchResult | None:
                async with sem:
                    magnet, infohash = await self._fetch_magnet(client, item["detail_url"])
                    if not magnet and not infohash:
                        return None
                    if not magnet and infohash:
                        from tream.utils.magnet import build_magnet

                        magnet = build_magnet(infohash, item["title"])

                    return SearchResult(
                        title=item["title"],
                        magnet=magnet,
                        infohash=infohash,
                        size=item["size"],
                        seeders=item["seeders"],
                        leechers=item["leechers"],
                        provider=self.name,
                        quality=extract_quality(item["title"]),
                        category="Video",
                    )

            results = await asyncio.gather(*(resolve_item(item) for item in candidates))
            return [r for r in results if r is not None]
