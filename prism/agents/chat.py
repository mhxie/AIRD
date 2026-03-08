"""Chat Agent — RAG Q&A over stored articles, with conversation logging."""

from __future__ import annotations

import uuid
import xxhash

from fastmcp import FastMCP

from ..config import LLMClient, PrismConfig
from ..db import Database

mcp = FastMCP("ChatAgent")

_db: Database | None = None
_config: PrismConfig | None = None
_llm: LLMClient | None = None
_session_id: str = ""


def init(db: Database, config: PrismConfig, llm: LLMClient) -> None:
    global _db, _config, _llm, _session_id
    _db, _config, _llm = db, config, llm
    _session_id = uuid.uuid4().hex[:12]


@mcp.tool()
async def search_articles(query: str, days: int = 30) -> list[dict]:
    """Full-text search over stored articles."""
    assert _db
    await _db.log_chat_message("user", f"[search] {query}", _session_id)
    articles = await _db.search_articles_since(query, days=days)
    return [
        {
            "id": a.id,
            "title": a.title,
            "link": a.link,
            "published_at": a.published_at,
            "snippet": (a.content_clean or "")[:200],
        }
        for a in articles
    ]


@mcp.tool()
async def ask_question(query: str) -> str:
    """RAG: retrieve relevant articles then answer the question with LLM."""
    assert _db and _llm and _config

    # Log the user query
    await _db.log_chat_message("user", query, _session_id)

    # Retrieve relevant articles
    articles = await _db.search_articles_since(query, days=30, limit=10)
    if not articles:
        answer = "No relevant articles found for your query."
        await _db.log_chat_message("assistant", answer, _session_id)
        return answer

    top_articles = articles[:5]
    rows = await _db.get_articles_with_results(article_ids=[a.id for a in top_articles if a.id])
    row_map = {a.id: (a, results) for a, results in rows if a.id is not None}

    # Build context from articles and their processed results
    context_parts = []
    for search_article in top_articles:
        if search_article.id not in row_map:
            continue
        a, results = row_map[search_article.id]
        summary = results.get("summarize", "") or (a.content_clean or "")[:500]
        context_parts.append(f"**{a.title}**\n{summary}\nLink: {a.link}")

    context = "\n\n---\n\n".join(context_parts)

    system = (
        "You are a helpful research assistant. Answer the user's question "
        "based on the following articles. Cite article titles when relevant. "
        f"Respond in {_config.processors.language}."
    )
    user_prompt = f"Articles:\n{context}\n\nQuestion: {query}"
    cache_key = xxhash.xxh64(
        "\0".join(["ask_question", _config.processors.model, system, user_prompt])
    ).hexdigest()

    answer = await _llm.complete(
        system=system,
        user=user_prompt,
        model=_config.processors.model,
        operation="chat",
        cache_key=cache_key,
    )

    # Log the answer
    await _db.log_chat_message("assistant", answer, _session_id)
    return answer


@mcp.tool()
async def get_recent(days: int = 1) -> list[dict]:
    """Get recent articles with their processed results."""
    assert _db
    rows = await _db.get_articles_with_results(days=days)
    return [
        {
            "id": a.id,
            "title": a.title,
            "link": a.link,
            "status": a.status,
            "image_url": a.image_url,
            "results": results,
        }
        for a, results in rows
    ]


@mcp.tool()
async def get_topic_summary(topic: str, days: int = 7) -> str:
    """Summarize a topic based on recent articles."""
    assert _db and _llm and _config

    await _db.log_chat_message("user", f"[topic_summary] {topic}", _session_id)

    articles = await _db.search_articles_since(topic, days=days, limit=20)
    if not articles:
        return f"No articles found about '{topic}' in the last {days} days."

    titles = [f"- {a.title}" for a in articles]
    system = (
        "Summarize the key themes and developments about the given topic "
        "based on these recent article titles. Be concise (2-4 sentences). "
        f"Respond in {_config.processors.language}."
    )
    user_prompt = f"Topic: {topic}\n\nRecent articles:\n" + "\n".join(titles)
    cache_key = xxhash.xxh64(
        "\0".join(["topic_summary", _config.processors.model, system, user_prompt])
    ).hexdigest()

    answer = await _llm.complete(
        system=system,
        user=user_prompt,
        model=_config.processors.model,
        operation="chat",
        cache_key=cache_key,
    )
    await _db.log_chat_message("assistant", answer, _session_id)
    return answer
