"""Preference Agent — evolve interest profile from chat history and reading patterns."""

from __future__ import annotations

import json

from fastmcp import FastMCP

from ..config import LLMClient, PrismConfig
from ..db import Database
from ..models import InterestEntry

mcp = FastMCP("PreferenceAgent")

_db: Database | None = None
_config: PrismConfig | None = None
_llm: LLMClient | None = None


def init(db: Database, config: PrismConfig, llm: LLMClient) -> None:
    global _db, _config, _llm
    _db, _config, _llm = db, config, llm


EVOLVE_SYSTEM_PROMPT = """\
You analyze a user's chat history and article reading patterns to understand \
their evolving research interests.

Given the chat history and current interest profile, produce an updated list of \
interest topics. For each topic, provide:
- topic: short label (2-4 words)
- weight: 0.0 (lost interest) to 2.0 (high priority). Use 1.0 for normal.
- reason: brief explanation of why this topic was added, boosted, or demoted

You may:
- Add new topics the user is clearly exploring
- Boost topics the user asks about frequently
- Demote topics with no recent activity
- Keep stable topics unchanged

Respond ONLY with a JSON array:
[{"topic": "...", "weight": 1.0, "reason": "..."}, ...]
"""

ANALYZE_SYSTEM_PROMPT = """\
Analyze this chat history and summarize the user's information needs. \
What topics do they care about? What depth do they want? \
What kinds of articles seem most useful to them?
Be concise (3-5 bullet points).
"""


@mcp.tool()
async def get_profile() -> list[dict]:
    """View the current interest profile with weights and sources."""
    assert _db
    entries = await _db.get_interest_profile(min_weight=-2.0)
    return [
        {
            "topic": e.topic,
            "weight": e.weight,
            "source": e.source,
            "reason": e.reason,
            "updated_at": str(e.updated_at) if e.updated_at else None,
        }
        for e in entries
    ]


@mcp.tool()
async def evolve_interests(days: int = 7) -> dict:
    """Analyze recent chat history and reading patterns to evolve interests.

    The LLM inspects what you've been asking about and searching for,
    then updates the interest profile with new/boosted/demoted topics.
    """
    assert _db and _llm and _config

    # Gather signals
    chat_messages = await _db.get_recent_chat_history(days=days, limit=200)
    current_profile = await _db.get_interest_profile(min_weight=-2.0)

    if not chat_messages:
        return {"evolved": False, "reason": "No chat history to analyze"}

    # Build context
    chat_text = "\n".join(
        f"[{m.role}] {m.content}" for m in reversed(chat_messages)
    )
    profile_text = "\n".join(
        f"- {e.topic} (weight={e.weight}, source={e.source})"
        for e in current_profile
    ) or "(empty — no interests yet)"

    user_prompt = (
        f"Current interest profile:\n{profile_text}\n\n"
        f"Recent chat history ({len(chat_messages)} messages):\n{chat_text}"
    )

    response = await _llm.complete(
        system=EVOLVE_SYSTEM_PROMPT,
        user=user_prompt,
        model=_config.processors.model,
        temperature=0.3,
        operation="clustering",
    )

    # Parse LLM response
    try:
        # Strip markdown code fences if present
        cleaned = response.strip()
        if cleaned.startswith("```"):
            cleaned = cleaned.split("\n", 1)[1]
        if cleaned.endswith("```"):
            cleaned = cleaned.rsplit("```", 1)[0]
        updates = json.loads(cleaned.strip())
    except (json.JSONDecodeError, IndexError):
        await _db.log_agent_action("preference", "evolve_failed", f"Could not parse: {response[:200]}")
        return {"evolved": False, "reason": "Failed to parse LLM response"}

    # Apply updates
    count = 0
    for item in updates:
        if not isinstance(item, dict) or "topic" not in item:
            continue
        entry = InterestEntry(
            topic=item["topic"],
            weight=float(item.get("weight", 1.0)),
            source="learned",
            reason=item.get("reason", ""),
        )
        await _db.upsert_interest(entry)
        count += 1

    await _db.log_agent_action(
        "preference", "evolve_interests",
        f"analyzed={len(chat_messages)} messages, updated={count} topics"
    )

    return {"evolved": True, "topics_updated": count, "messages_analyzed": len(chat_messages)}


@mcp.tool()
async def analyze_needs(days: int = 7) -> str:
    """Summarize what the user's information needs look like based on chat history."""
    assert _db and _llm and _config

    chat_messages = await _db.get_recent_chat_history(days=days, limit=100)
    if not chat_messages:
        return "No chat history to analyze."

    chat_text = "\n".join(
        f"[{m.role}] {m.content}" for m in reversed(chat_messages)
    )

    return await _llm.complete(
        system=ANALYZE_SYSTEM_PROMPT,
        user=chat_text,
        model=_config.processors.model,
        operation="chat",
    )


@mcp.tool()
async def add_interest(topic: str, weight: float = 1.0, reason: str = "") -> dict:
    """Manually add or boost an interest topic."""
    assert _db
    entry = InterestEntry(
        topic=topic, weight=weight, source="user", reason=reason or "manually added"
    )
    await _db.upsert_interest(entry)
    return {"topic": topic, "weight": weight, "source": "user"}


@mcp.tool()
async def remove_interest(topic: str) -> dict:
    """Remove a learned or user interest topic."""
    assert _db
    await _db.remove_interest(topic, source="learned")
    await _db.remove_interest(topic, source="user")
    return {"removed": topic}
