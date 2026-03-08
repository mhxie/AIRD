"""Key takeaways processor — bullet-point extraction."""

from __future__ import annotations

import logging
import xxhash

from ..config import LLMClient
from ..models import Article, ProcessedResult
from ..sources.web import fetch_article_content

log = logging.getLogger("prism.processors.takeaways")


class TakeawaysProcessor:
    """Extract 3-5 key takeaways as bullet points."""

    name = "takeaways"

    async def process(
        self,
        article: Article,
        llm: LLMClient,
        model: str = "gpt-5-mini",
        language: str = "中文",
    ) -> ProcessedResult:
        content = article.content_clean

        if article.link and len(content) < 200:
            extra = await fetch_article_content(article.link)
            content += extra

        system_prompt = (
            "Extract 3 to 5 key takeaways from this article as bullet points. "
            "Each takeaway should be concise and actionable. "
            f"Respond in {language}."
        )
        cache_key = xxhash.xxh64(
            "\0".join([self.name, model, language, system_prompt, content])
        ).hexdigest()

        try:
            result_text = await llm.complete(
                system=system_prompt,
                user=content,
                model=model,
                temperature=0.5,
                operation="takeaways",
                cache_key=cache_key,
            )
        except Exception:
            log.warning("Takeaways failed for %s", article.title, exc_info=True)
            result_text = "Failed to extract takeaways."

        if article.id is None or article.id <= 0:
            raise ValueError("TakeawaysProcessor requires an article with a valid database id.")

        return ProcessedResult(
            article_id=article.id,
            processor_name=self.name,
            result_text=result_text,
            language=language,
            model=model,
        )
