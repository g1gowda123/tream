import pytest
import httpx
from tream.core.search import search_all
from tream.providers.apibay import ApibayProvider
from tream.providers.base import SearchResult
from tream.providers.nyaa import NyaaProvider
from tream.providers.yts import YTSProvider


@pytest.mark.asyncio
async def test_yts_provider():
    mock_response = {
        "status": "ok",
        "data": {
            "movie_count": 1,
            "movies": [
                {
                    "title_long": "Blade Runner (1982)",
                    "torrents": [
                        {
                            "hash": "e36780c888d30e52516fa8a4f02fa5ac143cebb2",
                            "quality": "1080p",
                            "type": "bluray",
                            "seeds": 25,
                            "peers": 5,
                            "size_bytes": 2147483648,
                        }
                    ],
                }
            ],
        },
    }

    async def mock_handler(request):
        return httpx.Response(200, json=mock_response)

    transport = httpx.MockTransport(mock_handler)
    provider = YTSProvider()

    # Monkeypatch AsyncClient inside search
    original_client = httpx.AsyncClient

    def custom_client(**kwargs):
        kwargs["transport"] = transport
        return original_client(**kwargs)

    httpx.AsyncClient = custom_client
    try:
        results = await provider.search("blade runner")
        assert len(results) == 1
        assert "Blade Runner (1982)" in results[0].title
        assert results[0].quality == "1080P"
        assert results[0].seeders == 25
        assert results[0].size == 2147483648
    finally:
        httpx.AsyncClient = original_client


@pytest.mark.asyncio
async def test_apibay_provider():
    mock_items = [
        {
            "id": "12345",
            "name": "Ubuntu 22.04 LTS 64bit",
            "info_hash": "e36780c888d30e52516fa8a4f02fa5ac143cebb2",
            "leechers": "3",
            "seeders": "40",
            "size": "3654957056",
            "category": "300",
        },
        {
            "id": "0",
            "name": "No results returned",
            "info_hash": "0000000000000000000000000000000000000000",
            "leechers": "0",
            "seeders": "0",
            "size": "0",
            "category": "0",
        },
    ]

    async def mock_handler(request):
        return httpx.Response(200, json=mock_items)

    transport = httpx.MockTransport(mock_handler)
    provider = ApibayProvider()

    original_client = httpx.AsyncClient

    def custom_client(**kwargs):
        kwargs["transport"] = transport
        return original_client(**kwargs)

    httpx.AsyncClient = custom_client
    try:
        results = await provider.search("ubuntu")
        assert len(results) == 1
        assert results[0].title == "Ubuntu 22.04 LTS 64bit"
        assert results[0].seeders == 40
        assert results[0].category == "Applications"
    finally:
        httpx.AsyncClient = original_client


@pytest.mark.asyncio
async def test_nyaa_provider():
    mock_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0" xmlns:nyaa="https://nyaa.si/xmlns/nyaa">
      <channel>
        <title>Nyaa</title>
        <item>
          <title>[SubsPlease] Frieren - 28 (1080p) [ABCD1234].mkv</title>
          <nyaa:infoHash>e36780c888d30e52516fa8a4f02fa5ac143cebb2</nyaa:infoHash>
          <nyaa:seeders>120</nyaa:seeders>
          <nyaa:leechers>10</nyaa:leechers>
          <nyaa:size>1.4 GiB</nyaa:size>
          <nyaa:category>Anime - English-translated</nyaa:category>
        </item>
      </channel>
    </rss>
    """

    async def mock_handler(request):
        return httpx.Response(200, text=mock_xml)

    transport = httpx.MockTransport(mock_handler)
    provider = NyaaProvider()

    original_client = httpx.AsyncClient

    def custom_client(**kwargs):
        kwargs["transport"] = transport
        return original_client(**kwargs)

    httpx.AsyncClient = custom_client
    try:
        results = await provider.search("frieren")
        assert len(results) == 1
        assert "[SubsPlease] Frieren - 28" in results[0].title
        assert results[0].seeders == 120
        assert results[0].quality == "1080P"
        assert results[0].size == int(1.4 * 1024 * 1024 * 1024)
    finally:
        httpx.AsyncClient = original_client


@pytest.mark.asyncio
async def test_x1337_provider_stdlib_html_parser():
    from tream.providers.x1337 import X1337Provider

    search_html = """
    <html><body>
      <table class="table-list table">
        <tbody>
          <tr>
            <td class="coll-1 name">
              <a href="/sub/1/0/" class="icon"><i class="flaticon"></i></a>
              <a href="/torrent/12345/Dune-Part-Two-1080p/">Dune Part Two 1080p WEB-DL</a>
            </td>
            <td class="coll-2 seeds">250</td>
            <td class="coll-3 leeches">18</td>
            <td class="coll-date">Today</td>
            <td class="coll-4 size mob-uploader">2.4 GB<span class="seeds">250</span></td>
          </tr>
        </tbody>
      </table>
    </body></html>
    """
    detail_html = """
    <html><body>
      <a href="magnet:?xt=urn:btih:e36780c888d30e52516fa8a4f02fa5ac143cebb2&dn=Dune">Magnet Download</a>
    </body></html>
    """

    async def mock_handler(request):
        if "/search/" in request.url.path:
            return httpx.Response(200, text=search_html)
        return httpx.Response(200, text=detail_html)

    transport = httpx.MockTransport(mock_handler)
    provider = X1337Provider(base_url="https://1337x.to")

    original_client = httpx.AsyncClient

    def custom_client(**kwargs):
        kwargs["transport"] = transport
        return original_client(**kwargs)

    httpx.AsyncClient = custom_client
    try:
        results = await provider.search("dune")
        assert len(results) == 1
        assert results[0].title == "Dune Part Two 1080p WEB-DL"
        assert results[0].infohash == "e36780c888d30e52516fa8a4f02fa5ac143cebb2"
        assert results[0].seeders == 250
        assert results[0].leechers == 18
        assert results[0].quality == "1080P"
        assert results[0].size == int(2.4 * 1024 * 1024 * 1024)
    finally:
        httpx.AsyncClient = original_client


@pytest.mark.asyncio
async def test_yts_provider_falls_back_when_primary_fails():
    calls: list[str] = []

    async def mock_handler(request):
        calls.append(request.url.host)
        if request.url.host == "movies-api.accel.li":
            raise httpx.ConnectError("blocked")
        return httpx.Response(
            200,
            json={
                "status": "ok",
                "data": {
                    "movies": [
                        {
                            "title_long": "Blade Runner (1982)",
                            "torrents": [
                                {
                                    "hash": "e36780c888d30e52516fa8a4f02fa5ac143cebb2",
                                    "quality": "1080p",
                                    "type": "bluray",
                                    "seeds": 45,
                                    "peers": 3,
                                    "size_bytes": 1900000000,
                                }
                            ],
                        }
                    ]
                },
            },
        )

    transport = httpx.MockTransport(mock_handler)
    provider = YTSProvider()
    original_client = httpx.AsyncClient

    def custom_client(**kwargs):
        kwargs["transport"] = transport
        return original_client(**kwargs)

    httpx.AsyncClient = custom_client
    try:
        results = await provider.search("blade runner")
        assert len(calls) >= 2
        assert len(results) == 1
        assert results[0].title == "Blade Runner (1982) [1080p] bluray"
    finally:
        httpx.AsyncClient = original_client


@pytest.mark.asyncio
async def test_nyaa_provider_html_mirror_fallback():
    html = """
    <html><body><table><tbody>
      <tr class="default">
        <td><a href="/?c=1_2" title="Anime - English-translated"></a></td>
        <td colspan="2">
          <a href="/view/1#comments" class="comments">1</a>
          <a href="/view/1" title="[SubsPlease] Jujutsu Kaisen - 01 (1080p)">[SubsPlease] Jujutsu Kaisen - 01 (1080p)</a>
        </td>
        <td class="text-center">
          <a href="magnet:?xt=urn:btih:e36780c888d30e52516fa8a4f02fa5ac143cebb2&amp;dn=JJK">m</a>
        </td>
        <td class="text-center">1.4 GiB</td>
        <td class="text-center">2026-11-30</td>
        <td class="text-center">150</td>
        <td class="text-center">12</td>
        <td class="text-center">500</td>
      </tr>
    </tbody></table></body></html>
    """

    async def mock_handler(request):
        if request.url.host == "nyaa.si":
            raise httpx.ConnectError("blocked")
        return httpx.Response(200, text=html)

    transport = httpx.MockTransport(mock_handler)
    provider = NyaaProvider()
    original_client = httpx.AsyncClient

    def custom_client(**kwargs):
        kwargs["transport"] = transport
        return original_client(**kwargs)

    httpx.AsyncClient = custom_client
    try:
        results = await provider.search("jujutsu")
        assert len(results) == 1
        assert results[0].title == "[SubsPlease] Jujutsu Kaisen - 01 (1080p)"
        assert results[0].seeders == 150
        assert results[0].leechers == 12
        assert results[0].quality == "1080P"
        assert results[0].category == "Anime - English-translated"
    finally:
        httpx.AsyncClient = original_client


@pytest.mark.asyncio
async def test_knaben_provider():
    from tream.providers.knaben import KnabenProvider

    mock_response = {
        "hits": [
            {
                "title": "Severance - S01 - Mp4 x264 AC3 1080p",
                "hash": "34FF1FAE9661D72152FB1FC31E27C15297072654",
                "magnetUrl": "magnet:?xt=urn:btih:34FF1FAE9661D72152FB1FC31E27C15297072654&dn=Severance",
                "bytes": 10575330041,
                "liveSeeders": 826,
                "livePeers": 331,
                "seeders": 914,
                "peers": 364,
                "category": "TV / HD",
            }
        ]
    }

    async def mock_handler(request):
        return httpx.Response(200, json=mock_response)

    transport = httpx.MockTransport(mock_handler)
    provider = KnabenProvider()
    original_client = httpx.AsyncClient

    def custom_client(**kwargs):
        kwargs["transport"] = transport
        return original_client(**kwargs)

    httpx.AsyncClient = custom_client
    try:
        results = await provider.search("severance")
        assert len(results) == 1
        assert results[0].provider == "knaben"
        assert results[0].seeders == 826
        assert results[0].leechers == 331
        assert results[0].quality == "1080P"
        assert results[0].size == 10575330041
    finally:
        httpx.AsyncClient = original_client
