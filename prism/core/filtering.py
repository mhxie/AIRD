"""LLM-based interest and noise filtering for articles, using evolved profile."""

from __future__ import annotations

from dataclasses import dataclass
import logging
import re

from ..config import LLMClient
from ..db import Database
from ..models import Article

ID_PATTERN = re.compile(r"^\d+:\s")
log = logging.getLogger("prism.core.filtering")

FILTER_SYSTEM_PROMPT = (
    "You are a smart assistant that filters article titles "
    "based on the user's interest profile. Specifically, you should exclude "
    "titles that are advertisements, including promotions, sales, "
    "sponsored content, and any other form of paid content.\n\n"
    "The interest profile contains weighted topics:\n"
    "- weight > 0: interested (higher = more important)\n"
    "- weight < 0: actively avoid these topics\n"
    "Prioritize articles that match high-weight interests."
)


@dataclass
class FilterOutcome:
    passed: list[Article]
    failed_ids: set[int]


def extract_ids_from_response(response_text: str) -> list[str]:
    """Extract IDs from the LLM filter response text."""
    ids = []
    for line in response_text.split("\n"):
        if ID_PATTERN.match(line):
            id_only = line.split(":", 1)[0].strip()
            ids.append(id_only)
    return ids


async def build_interest_context(
    db: Database,
    seed_interest_tags: list[str],
    seed_noise_tags: list[str],
) -> str:
    """Build a combined interest description from DB profile + config seeds.

    The DB profile (learned + user entries) takes priority. Config seeds
    are used as fallback when no evolved profile exists.
    """
    profile = await db.get_interest_profile(min_weight=-2.0)

    if profile:
        # Group by positive (interest) and negative (avoid)
        interests = [
            f"{e.topic} (weight={e.weight})"
            for e in profile if e.weight > 0
        ]
        avoid = [
            f"{e.topic}"
            for e in profile if e.weight < 0
        ]
        parts = []
        if interests:
            parts.append(f"Interested in: {', '.join(interests)}")
        if avoid:
            parts.append(f"Avoid: {', '.join(avoid)}")
        return "\n".join(parts)
    else:
        # No evolved profile yet — fall back to config seeds
        parts = []
        if seed_interest_tags:
            parts.append(f"Interest tags: {seed_interest_tags}")
        if seed_noise_tags:
            parts.append(f"Noise tags to exclude: {seed_noise_tags}")
        return "\n".join(parts)


async def filter_by_interest(
    articles: list[Article],
    interest_tags: list[str],
    noise_tags: list[str],
    llm: LLMClient,
    db: Database | None = None,
    model: str = "gpt-5-mini",
    batch_size: int = 30,
) -> FilterOutcome:
    """Filter articles by interest using LLM + evolved profile.

    If a Database is provided, the evolved interest profile is used.
    Otherwise falls back to static interest/noise tags from config.
    """
    if not articles:
        return FilterOutcome(passed=[], failed_ids=set())

    # Build interest context — evolved profile preferred over static tags
    if db:
        interest_context = await build_interest_context(db, interest_tags, noise_tags)
    else:
        interest_context = (
            f"Interest tags: {interest_tags}\n"
            f"Noise tags to exclude: {noise_tags}"
        )

    id_map = {str(i): article for i, article in enumerate(articles)}
    all_ids = list(id_map.keys())
    interested_articles: list[Article] = []
    failed_ids: set[int] = set()

    for i in range(0, len(all_ids), batch_size):
        chunk = all_ids[i : i + batch_size]
        prompt_titles = [f"{aid}: {id_map[aid].title}" for aid in chunk]
        prompt = (
            f"User interest profile:\n{interest_context}\n\n"
            f"Filter these titles — return only those matching the user's interests.\n\n"
            f"Titles:\n" + "\n".join(prompt_titles) + "\n"
        )

        try:
            response_text = await llm.complete(
                system=FILTER_SYSTEM_PROMPT,
                user=prompt,
                model=model,
                temperature=0.3,
                operation="filtering",
            )
        except Exception:
            log.warning("Filter batch failed", exc_info=True)
            failed_ids.update(a.id for a in (id_map[aid] for aid in chunk) if a.id is not None)
            continue

        interested_ids = extract_ids_from_response(response_text)
        interested_articles.extend(
            id_map[aid] for aid in interested_ids if aid in id_map
        )

    # Deduplicate by title_hash
    seen = set()
    unique = []
    for a in interested_articles:
        if a.title_hash not in seen:
            seen.add(a.title_hash)
            unique.append(a)

    return FilterOutcome(passed=unique, failed_ids=failed_ids)
