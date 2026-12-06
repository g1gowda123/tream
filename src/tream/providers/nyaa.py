from html.parser import HTMLParser
import xml.etree.ElementTree as ET
import httpx
from tream.providers.base import SearchProvider, SearchResult, extract_quality
from tream.utils.cache import parse_buffer_size
from tream.utils.magnet import build_magnet, parse_magnet

_DEFAULT_RSS_URL = "https://nyaa.si/"
_FALLBACK_BASES = ["https://nyaa.iss.ink", "https://nyaa.eu"]
_NYAA_NS = {"nyaa": "https://nyaa.si/xmlns/nyaa"}


class _NyaaHTMLParser(HTMLParser):
    """Parse torrent rows from Nyaa HTML search pages (fallback when RSS is blocked)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[dict] = []
        self._in_tbody = False
        self._in_tr = False
        self._in_td = False
        self._td_idx = -1
        self._cur_td: list[str] = []
        self._row: dict = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "tbody":
            self._in_tbody = True
            return
        if not self._in_tbody:
            return
        if tag == "tr":
            self._in_tr = True
            self._td_idx = -1
            self._row = {"title": "", "category": "Anime", "magnet": "", "cols": []}
        elif tag == "td" and self._in_tr:
            self._in_td = True
            self._td_idx += 1
            self._cur_td = []
        elif tag == "a" and self._in_td:
            href = attr_map.get("href") or ""
            title_attr = attr_map.get("title") or ""
            if self._td_idx == 0 and title_attr:
                self._row["category"] = title_attr.strip()
            elif self._td_idx == 1 and href.startswith("/view/") and "#comments" not in href:
                if title_attr:
                    self._row["title"] = title_attr.strip()
            elif href.startswith("magnet:?"):
                self._row["magnet"] = href

    def handle_endtag(self, tag: str) -> None:
        if tag == "tbody":
            self._in_tbody = False
        elif tag == "td" and self._in_td:
            self._row["cols"].append("".join(self._cur_td).strip())
            self._in_td = False
        elif tag == "tr" and self._in_tr:
            self._in_tr = False
            if self._row.get("title") and self._row.get("magnet"):
                self.rows.append(self._row)

    def handle_data(self, data: str) -> None:
        if self._in_td:
            self._cur_td.append(data)


def _parse_nyaa_rss(xml_content: str, provider_name: str) -> list[SearchResult]:
    try:
        root = ET.fromstring(xml_content)
    except Exception:
        return []

    channel = root.find("channel")
    if channel is None:
        return []

    results: list[SearchResult] = []
    for item in channel.findall("item"):
        title_elem = item.find("title")
        title = title_elem.text.strip() if title_elem is not None and title_elem.text else ""

        hash_elem = item.find("nyaa:infoHash", _NYAA_NS)
        if hash_elem is None or not hash_elem.text:
            continue
        infohash = hash_elem.text.strip().lower()

        seeders_elem = item.find("nyaa:seeders", _NYAA_NS)
        seeders = int(seeders_elem.text.strip()) if seeders_elem is not None and seeders_elem.text else 0

        leechers_elem = item.find("nyaa:leechers", _NYAA_NS)
        leechers = int(leechers_elem.text.strip()) if leechers_elem is not None and leechers_elem.text else 0

        size_elem = item.find("nyaa:size", _NYAA_NS)
        size_str = size_elem.text.strip() if size_elem is not None and size_elem.text else ""
        size = 0
        if size_str:
            try:
                size = parse_buffer_size(size_str)
            except ValueError:
                size = 0

        category_elem = item.find("nyaa:category", _NYAA_NS)
        category = category_elem.text.strip() if category_elem is not None and category_elem.text else "Anime"

        results.append(
            SearchResult(
                title=title,
                magnet=build_magnet(infohash, title),
                infohash=infohash,
                size=size,
                seeders=seeders,
                leechers=leechers,
                provider=provider_name,
                quality=extract_quality(title),
                category=category,
            )
        )
    return results


def _parse_nyaa_html(html_content: str, provider_name: str) -> list[SearchResult]:
    parser = _NyaaHTMLParser()
    parser.feed(html_content)
    parser.close()

    results: list[SearchResult] = []
    for row in parser.rows:
        cols = row["cols"]
        if len(cols) < 7:
            continue
        try:
            info = parse_magnet(row["magnet"])
        except ValueError:
            continue

        size = 0
        try:
            size = parse_buffer_size(cols[3])
        except ValueError:
            size = 0

        try:
            seeders = int(cols[5].replace(",", ""))
        except (ValueError, TypeError):
            seeders = 0

        try:
            leechers = int(cols[6].replace(",", ""))
        except (ValueError, TypeError):
            leechers = 0

        title = row["title"]
        results.append(
            SearchResult(
                title=title,
                magnet=row["magnet"],
                infohash=info.infohash,
                size=size,
                seeders=seeders,
                leechers=leechers,
                provider=provider_name,
                quality=extract_quality(title),
                category=row["category"],
            )
        )
    return results


class NyaaProvider(SearchProvider):
    name: str = "nyaa"

    def __init__(self, base_url: str = _DEFAULT_RSS_URL, timeout: float = 8.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    async def search(self, query: str) -> list[SearchResult]:
        self.last_error = None
        headers = {"User-Agent": "Mozilla/5.0 tream/1.0"}
        bases = [self.base_url]
        if self.base_url == _DEFAULT_RSS_URL.rstrip("/"):
            bases.extend(b for b in _FALLBACK_BASES if b != self.base_url)

        got_ok_response = False
        last_err: str | None = None
        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True) as client:
            for idx, base in enumerate(bases):
                # Primary nyaa.si exposes clean RSS; mirrors often serve HTML only
                if idx == 0:
                    try:
                        resp = await client.get(
                            f"{base}/?page=rss",
                            params={"q": query, "c": "0_0", "f": "0"},
                            headers=headers,
                        )
                        if resp.status_code == 200 and "<rss" in resp.text[:300]:
                            return _parse_nyaa_rss(resp.text, self.name)
                        if resp.status_code != 200:
                            last_err = f"HTTP {resp.status_code}"
                    except Exception as err:
                        last_err = str(err) or type(err).__name__

                try:
                    resp = await client.get(
                        f"{base}/",
                        params={"f": "0", "c": "0_0", "q": query},
                        headers=headers,
                    )
                    if resp.status_code == 200:
                        got_ok_response = True
                        if "<tbody" in resp.text:
                            parsed = _parse_nyaa_html(resp.text, self.name)
                            if parsed:
                                return parsed
                    else:
                        last_err = f"HTTP {resp.status_code}"
                except Exception as err:
                    last_err = str(err) or type(err).__name__
                    continue

        if not got_ok_response:
            self.last_error = last_err or "all mirrors failed"
        return []
