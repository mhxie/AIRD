"""Scraper Agent — fetch, dedup, filter, store articles."""

from __future__ import annotations

from fastmcp import FastMCP

from ..config import LLMClient, PrismConfig
from ..core.filtering import filter_by_interest
from ..db import Database
from ..sources.rss import RSSSource
from ..sources.web import WebSource

mcp = FastMCP("ScraperAgent")

# These will be set during server initialization
_db: Database | None = None
_config: PrismConfig | None = None
_llm: LLMClient | None = None


def init(db: Database, config: PrismConfig, llm: LLMClient) -> None:
    global _db, _config, _llm
    _db, _config, _llm = db, config, llm


SOURCE_MAP = {
    "rss": RSSSource(),
    "web": WebSource(),
}


@mcp.tool()
async def fetch_sources(source_types: list[str] | None = None) -> dict:
    """Fetch articles from configured or specified sources."""
    assert _db and _config
    sources_config = _config.sources
    types_to_fetch = source_types or []

    if not types_to_fetch:
        if sources_config.rss.enabled:
            types_to_fetch.append("rss")
        if sources_config.web.enabled:
            types_to_fetch.append("web")

    all_articles = []
    for stype in types_to_fetch:
        adapter = SOURCE_MAP.get(stype)
        if not adapter:
            continue
        config_dict = getattr(sources_config, stype, None)
        if config_dict:
            articles = await adapter.fetch(config_dict.model_dump())
            all_articles.extend(articles)

    # Store (dedup via UNIQUE on title_hash)
    inserted_ids = await _db.insert_articles(all_articles)
    await _db.log_agent_action(
        "scraper", "fetch_sources",
        f"fetched={len(all_articles)}, inserted={len(inserted_ids)}"
    )

    return {
        "fetched": len(all_articles),
        "new_inserted": len(inserted_ids),
        "duplicates_skipped": len(all_articles) - len(inserted_ids),
    }


@mcp.tool()
async def filter_articles(article_ids: list[int] | None = None) -> dict:
    """Run LLM interest/noise filtering on new articles."""
    assert _db and _config and _llm

    if article_ids:
        articles = await _db.get_articles_by_ids(article_ids)
    else:
        articles = await _db.get_articles_by_status("new")

    if not articles:
        return {"filtered_in": 0, "filtered_out": 0}

    outcome = await filter_by_interest(
        articles,
        interest_tags=_config.filtering.interest_tags,
        noise_tags=_config.filtering.noise_tags,
        llm=_llm,
        db=_db,
        model=_config.filtering.model,
        batch_size=_config.filtering.batch_size,
    )

    passed_ids = {a.id for a in outcome.passed if a.id}
    all_ids = {a.id for a in articles if a.id}
    failed_ids = outcome.failed_ids
    rejected_ids = all_ids - passed_ids - failed_ids

    await _db.update_articles_status(list(passed_ids), "filtered_in")
    await _db.update_articles_status(list(rejected_ids), "filtered_out")

    await _db.log_agent_action(
        "scraper", "filter_articles",
        f"in={len(passed_ids)}, out={len(rejected_ids)}, failed={len(failed_ids)}"
    )

    return {
        "filtered_in": len(passed_ids),
        "filtered_out": len(rejected_ids),
        "filter_failed": len(failed_ids),
    }


@mcp.tool()
async def run_scrape_pipeline() -> dict:
    """Full pipeline: fetch → dedup → filter → store."""
    assert _llm
    _llm.reset_run()
    fetch_result = await fetch_sources()
    filter_result = await filter_articles()
    return {**fetch_result, **filter_result, "token_usage": _llm.usage}


@mcp.tool()
async def get_scrape_status() -> dict:
    """Get current scrape status — article counts by status."""
    assert _db
    stats = await _db.get_stats()
    return {
        "total_articles": stats.get("articles", 0),
        "by_status": stats.get("articles_by_status", {}),
    }
