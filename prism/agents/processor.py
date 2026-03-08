"""Processor Agent — run processing templates on articles."""

from __future__ import annotations

import asyncio

from fastmcp import FastMCP

from ..config import LLMClient, PrismConfig
from ..db import Database
from ..models import ProcessedResult
from ..processors import ProcessorRegistry, create_default_registry

mcp = FastMCP("ProcessorAgent")

_db: Database | None = None
_config: PrismConfig | None = None
_llm: LLMClient | None = None
_registry: ProcessorRegistry | None = None


def init(db: Database, config: PrismConfig, llm: LLMClient) -> None:
    global _db, _config, _llm, _registry
    _db, _config, _llm = db, config, llm
    _registry = create_default_registry()


@mcp.tool()
async def process_articles(
    processor_name: str, article_ids: list[int] | None = None
) -> dict:
    """Run a specific processor on articles. Defaults to filtered_in articles."""
    assert _db and _config and _llm and _registry
    processor = _registry.get(processor_name)

    if article_ids:
        candidate_articles = await _db.get_articles_by_ids(article_ids)
    else:
        candidate_articles = await _db.get_articles_by_statuses(["filtered_in", "processed"])

    already_processed_ids = await _db.get_processed_article_ids(processor_name)
    articles = [a for a in candidate_articles if a.id and a.id not in already_processed_ids]

    if not articles:
        return {
            "processed": 0,
            "skipped_existing": len(candidate_articles),
            "processor": processor_name,
        }

    process_size = _config.processors.process_size
    processed = 0

    async def _process_one(article):
        nonlocal processed
        result: ProcessedResult = await processor.process(
            article,
            _llm,
            model=_config.processors.model,
            language=_config.processors.language,
        )
        result.article_id = article.id
        inserted_id = await _db.insert_processed_result(result)
        if inserted_id is not None:
            processed += 1

    # Process in batches with concurrency limit
    semaphore = asyncio.Semaphore(process_size)

    async def _bounded(article):
        async with semaphore:
            await _process_one(article)

    await asyncio.gather(*[_bounded(a) for a in articles])

    # Mark as processed
    await _db.update_articles_status(
        [a.id for a in articles if a.id], "processed"
    )

    await _db.log_agent_action(
        "processor", f"process_{processor_name}",
        f"processed={processed}"
    )

    return {
        "processed": processed,
        "skipped_existing": len(candidate_articles) - len(articles),
        "processor": processor_name,
    }


@mcp.tool()
async def run_all_processors(article_ids: list[int] | None = None) -> dict:
    """Run all configured processors on articles."""
    assert _db and _config and _registry and _llm
    _llm.reset_run()

    if article_ids is None:
        candidates = await _db.get_articles_by_statuses(["filtered_in", "processed"])
        article_ids = [a.id for a in candidates if a.id]

    results = {}
    for name in _config.processors.enabled:
        if name in _registry.list_all():
            result = await process_articles(name, article_ids)
            results[name] = result
    results["token_usage"] = _llm.usage
    return results


@mcp.tool()
async def list_processors() -> list[str]:
    """List available processor templates."""
    assert _registry
    return _registry.list_all()


@mcp.tool()
async def get_processing_status() -> dict:
    """Get processing status — counts by processor."""
    assert _db and _registry
    status = {}
    for name in _registry.list_all():
        results = await _db.get_results_by_processor(name, limit=1)
        status[name] = {
            "total": await _db.count_results_by_processor(name),
            "last_run": results[0].created_at.isoformat() if results else None,
        }
    return status
