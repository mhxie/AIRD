"""RSS/Atom feed source adapter."""

from __future__ import annotations

import asyncio
import logging

import feedparser

from ..core.identity import make_article_hash, normalize_url
from ..core.html_utils import clean_html_content, find_first_image
from ..models import Article

log = logging.getLogger("prism.sources.rss")


class RSSSource:
    """Fetch articles from RSS/Atom feeds."""

    name = "rss"

    async def fetch(self, config: dict) -> list[Article]:
        urls: list[str] = config.get("urls", [])
        articles: list[Article] = []

        for url in urls:
            try:
                # feedparser is synchronous, run in executor
                feed = await asyncio.to_thread(feedparser.parse, url)
                if feed.bozo:
                    log.warning(
                        "feedparser reported a parse issue for %s: %s",
                        url,
                        feed.bozo_exception,
                    )
                    if not feed.entries:
                        log.warning("Skipping %s because no entries were parsed", url)
                        continue

                for entry in feed.entries:
                    # Get raw content
                    content_raw = ""
                    if hasattr(entry, "content") and isinstance(entry.content, list):
                        content_raw = "".join(item.value for item in entry.content)
                    elif hasattr(entry, "description"):
                        content_raw = entry.description

                    entry_link = normalize_url(getattr(entry, "link", ""))
                    entry_id = str(getattr(entry, "id", "") or getattr(entry, "guid", "")).strip()
                    published = getattr(entry, "published", "")
                    image_url = find_first_image(content_raw)
                    content_clean = clean_html_content(content_raw)

                    articles.append(
                        Article(
                            title=entry.title,
                            title_hash=make_article_hash("rss", entry_id, entry_link, url, entry.title, published),
                            link=entry_link,
                            source_url=url,
                            source_type="rss",
                            published_at=published,
                            content_raw=content_raw,
                            content_clean=content_clean,
                            image_url=image_url,
                        )
                    )
            except Exception:
                log.warning("Error fetching RSS from %s", url, exc_info=True)

        log.info("RSS fetched %s articles from %s feeds", len(articles), len(urls))
        return articles