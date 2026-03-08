"""Memory Agent — compact, cluster, and prune the knowledge base."""

from __future__ import annotations

from fastmcp import FastMCP

from ..config import LLMClient, PrismConfig
from ..db import Database
from ..models import TopicCluster

mcp = FastMCP("MemoryAgent")

_db: Database | None = None
_config: PrismConfig | None = None
_llm: LLMClient | None = None


def init(db: Database, config: PrismConfig, llm: LLMClient) -> None:
    global _db, _config, _llm
    _db, _config, _llm = db, config, llm


@mcp.tool()
async def compact_memory() -> dict:
    """Clean up low-value rejected articles while keeping useful history."""
    assert _db
    pruned = await _db.prune_articles_by_statuses(["filtered_out"], days=7)
    await _db.log_agent_action("memory", "compact", f"pruned_filtered_out={pruned}")
    stats = await _db.get_stats()
    return {"total_articles": stats.get("articles", 0), "cleaned": pruned}


@mcp.tool()
async def cluster_topics(days: int = 7) -> dict:
    """Use LLM to cluster recent articles into topics."""
    assert _db and _llm and _config

    articles = await _db.get_recent_articles(days=days)
    if not articles:
        return {"clusters": 0}

    titles = [f"{a.id}: {a.title}" for a in articles if a.id]

    system = (
        "Group these articles by topic. Return one topic per line in format:\n"
        "TOPIC_NAME | article_id1, article_id2, ...\n"
        "Use concise topic names (2-4 words)."
    )
    user_prompt = "Articles:\n" + "\n".join(titles)

    response = await _llm.complete(
        system=system, user=user_prompt, model=_config.processors.model,
        temperature=0.3, operation="clustering",
    )

    clusters_created = 0
    for line in response.strip().split("\n"):
        if "|" not in line:
            continue
        parts = line.split("|", 1)
        topic_name = parts[0].strip()
        try:
            article_ids = [int(x.strip()) for x in parts[1].split(",") if x.strip().isdigit()]
        except (ValueError, IndexError):
            continue

        if topic_name and article_ids:
            cluster = TopicCluster(name=topic_name, article_ids=article_ids)
            await _db.insert_cluster(cluster)
            clusters_created += 1

    await _db.log_agent_action("memory", "cluster_topics", f"clusters={clusters_created}")
    return {"clusters_created": clusters_created, "articles_analyzed": len(articles)}


@mcp.tool()
async def prune_old(days: int | None = None) -> dict:
    """Remove articles older than the specified number of days."""
    assert _db and _config
    retention_days = days if days is not None else _config.storage.max_article_age_days
    pruned = await _db.prune_old_articles(days=retention_days)
    await _db.log_agent_action("memory", "prune", f"pruned={pruned}, days={retention_days}")
    return {"pruned": pruned, "days": retention_days}


@mcp.tool()
async def get_stats() -> dict:
    """Get storage and knowledge base statistics."""
    assert _db
    return await _db.get_stats()
