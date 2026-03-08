"""Generic web page scraping source adapter."""

from __future__ import annotations

import asyncio
import logging
from typing import Optional

import httpx

from ..core.identity import make_article_hash, normalize_url
from ..core.html_utils import clean_html_content, find_first_image
from ..models import Article

log = logging.getLogger("prism.sources.web")
_CACHE: dict[str, str] = {}
_CACHE_LOCK = asyncio.Lock()
_CLIENT: Optional[httpx.AsyncClient] = None
_CLIENT_LOCK = asyncio.Lock()


async def _get_client() -> httpx.AsyncClient:
    """Get or create a shared HTTP client for web fetching."""
    global _CLIENT
    async with _CLIENT_LOCK:
        if _CLIENT is None or _CLIENT.is_closed:
            _CLIENT = httpx.AsyncClient(timeout=30, follow_redirects=True)
        return _CLIENT


async def close_shared_client() -> None:
    """Close the shared HTTP client."""
    global _CLIENT
    async with _CLIENT_LOCK:
        if _CLIENT is not None and not _CLIENT.is_closed:
            await _CLIENT.aclose()
        _CLIENT = None


class WebSource:
    """Fetch articles from web pages."""

    name = "web"

    async def fetch(self, config: dict) -> list[Article]:
        urls: list[str] = config.get("urls", [])
        articles: list[Article] = []
        client = await _get_client()

        for url in urls:
            try:
                response = await client.get(url)
                response.raise_for_status()
                html = response.text
                normalized_url = normalize_url(url)
                image_url = find_first_image(html)
                content_clean = clean_html_content(html)

                title = normalized_url.split("/")[-1] or normalized_url or url

                articles.append(
                    Article(
                        title=title,
                        title_hash=make_article_hash("web", normalized_url, title),
                        link=normalized_url,
                        source_url=normalized_url,
                        source_type="web",
                        content_raw=html,
                        content_clean=content_clean,
                        image_url=image_url,
                    )
                )
            except Exception:
                log.warning("Error fetching web page %s", url, exc_info=True)

        log.info("Web fetched %s articles from %s URLs", len(articles), len(urls))
        return articles


async def fetch_article_content(url: str) -> str:
    """Fetch and clean content from a URL. Thread-safe with async lock."""
    async with _CACHE_LOCK:
        if url in _CACHE:
            return _CACHE[url]

    try:
        client = await _get_client()
        response = await client.get(url)
        response.raise_for_status()
        cleaned = clean_html_content(response.text)
        async with _CACHE_LOCK:
            _CACHE[url] = cleaned
        return cleaned
    except Exception:
        log.warning("Error fetching article content from %s", url, exc_info=True)
        return ""
