"""Concise summary processor — mirrors current AIRD behavior."""

from __future__ import annotations

import logging
import xxhash

from ..config import LLMClient
from ..models import Article, ProcessedResult
from ..sources.web import fetch_article_content

log = logging.getLogger("prism.processors.summarize")


class SummarizeProcessor:
    """Generate a concise summary (50-200 chars) of an article."""

    name = "summarize"

    async def process(
        self,
        article: Article,
        llm: LLMClient,
        model: str = "gpt-5-mini",
        language: str = "中文",
    ) -> ProcessedResult:
        content = article.content_clean

        # Enrich short articles by fetching full content
        if article.link and len(content) < 200:
            extra = await fetch_article_content(article.link)
            content += extra

        system_prompt = (
            "Exclude any references to author publicity and promotion and "
            "the summary should be straightforward within 50 to 200 characters "
            f"in {language}."
        )
        cache_key = xxhash.xxh64(
            "\0".join([self.name, model, language, system_prompt, content])
        ).hexdigest()

        try:
            result_text = await llm.complete(
                system=system_prompt,
                user=content,
                model=model,
                temperature=0.7,
                operation="summarize",
                cache_key=cache_key,
            )
        except Exception:
            log.warning("Summarize failed for %s", article.title, exc_info=True)
            result_text = content[:200] if content else "Failed to summarize."

        if article.id is None or article.id <= 0:
            raise ValueError("SummarizeProcessor requires an article with a valid database id.")

        return ProcessedResult(
            article_id=article.id,
            processor_name=self.name,
            result_text=result_text,
            language=language,
            model=model,
        )
