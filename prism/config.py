"""Configuration management with Pydantic validation."""

from __future__ import annotations

import asyncio
import json
from datetime import date, datetime
from pathlib import Path
from typing import Optional, Protocol

from openai import AsyncOpenAI
from pydantic import BaseModel, Field


class RSSSourceConfig(BaseModel):
    urls: list[str] = Field(default_factory=list)
    enabled: bool = True


class WebSourceConfig(BaseModel):
    urls: list[str] = Field(default_factory=list)
    enabled: bool = False


class SourcesConfig(BaseModel):
    rss: RSSSourceConfig = Field(default_factory=RSSSourceConfig)
    web: WebSourceConfig = Field(default_factory=WebSourceConfig)


class FilteringConfig(BaseModel):
    interest_tags: list[str] = Field(default_factory=list)
    noise_tags: list[str] = Field(default_factory=list)
    model: str = "gpt-5-mini"
    batch_size: int = 30


class ProcessorsConfig(BaseModel):
    enabled: list[str] = Field(default_factory=lambda: ["summarize"])
    model: str = "gpt-5-mini"
    language: str = "中文"
    max_tokens: int = 500
    process_size: int = 8


class ScheduleConfig(BaseModel):
    scrape_interval_hours: int = 4
    daily_email_time: str = "08:00"
    timezone: str = "America/Los_Angeles"


class EmailConfig(BaseModel):
    credentials_path: str = "credentials.json"
    token_path: str = "token.json"
    from_address: str = ""
    recipients: list[str] = Field(default_factory=list)


class TokenLimits(BaseModel):
    """Per-operation max_tokens (output) to control costs per call."""

    filtering: int = 300
    summarize: int = 200
    takeaways: int = 400
    chat: int = 800
    clustering: int = 500
    default: int = 500


class BudgetConfig(BaseModel):
    """Token budgets to prevent runaway spending."""

    max_tokens_per_run: int = 100_000
    max_tokens_per_day: int = 500_000


class LLMConfig(BaseModel):
    api_key: str = ""
    base_url: Optional[str] = None
    token_limits: TokenLimits = Field(default_factory=TokenLimits)
    budget: BudgetConfig = Field(default_factory=BudgetConfig)


class StorageConfig(BaseModel):
    db_path: str = "prism.db"
    max_article_age_days: int = 90


class ServerConfig(BaseModel):
    host: str = "0.0.0.0"
    port: int = 8000


class PrismConfig(BaseModel):
    sources: SourcesConfig = Field(default_factory=SourcesConfig)
    filtering: FilteringConfig = Field(default_factory=FilteringConfig)
    processors: ProcessorsConfig = Field(default_factory=ProcessorsConfig)
    schedule: ScheduleConfig = Field(default_factory=ScheduleConfig)
    email: EmailConfig = Field(default_factory=EmailConfig)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    storage: StorageConfig = Field(default_factory=StorageConfig)
    server: ServerConfig = Field(default_factory=ServerConfig)


def load_config(config_path: str = "config.json") -> PrismConfig:
    """Load and validate configuration from a JSON file."""
    path = Path(config_path)
    if path.exists():
        with open(path) as f:
            data = json.load(f)
        return PrismConfig.model_validate(data)
    return PrismConfig()


class TokenBudgetExceeded(Exception):
    """Raised when a token budget (per-run or per-day) is exceeded."""


class LLMCacheStore(Protocol):
    """Minimal interface for persistent LLM response caching."""

    async def get_llm_cache(self, cache_key: str) -> str | None: ...

    async def put_llm_cache(
        self, cache_key: str, operation: str, model: str, result_text: str
    ) -> None: ...


class LLMClient:
    """Async OpenAI client with per-call, per-run, and per-day token budgets."""

    def __init__(self, config: LLMConfig):
        kwargs: dict = {"api_key": config.api_key}
        if config.base_url:
            kwargs["base_url"] = config.base_url
        self._client = AsyncOpenAI(**kwargs)
        self._limits = config.token_limits
        self._budget = config.budget

        # Budget tracking
        self._lock = asyncio.Lock()
        self._run_tokens = 0
        self._day_tokens = 0
        self._current_day: date = datetime.utcnow().date()
        self._cache_hits = 0
        self._cache_store: LLMCacheStore | None = None

    def attach_cache(self, cache_store: LLMCacheStore) -> None:
        """Attach a persistent cache backend for reusable LLM responses."""
        self._cache_store = cache_store

    def max_tokens_for(self, operation: str) -> int:
        """Get the per-call max_tokens limit for a named operation."""
        return getattr(self._limits, operation, self._limits.default)

    @property
    def usage(self) -> dict:
        """Current budget usage."""
        return {
            "run_tokens": self._run_tokens,
            "run_limit": self._budget.max_tokens_per_run,
            "day_tokens": self._day_tokens,
            "day_limit": self._budget.max_tokens_per_day,
            "cache_hits": self._cache_hits,
            "date": str(self._current_day),
        }

    def reset_run(self) -> None:
        """Reset the per-run counter. Call at the start of each pipeline run."""
        self._run_tokens = 0
        self._cache_hits = 0

    def _rollover_day_if_needed(self) -> None:
        """Reset the daily counter when the UTC date changes."""
        today = datetime.utcnow().date()
        if today != self._current_day:
            self._day_tokens = 0
            self._current_day = today

    def _track_usage_locked(self, total_tokens: int) -> None:
        """Update counters. Caller must hold `_lock`."""
        self._rollover_day_if_needed()
        self._run_tokens += total_tokens
        self._day_tokens += total_tokens

    def _check_budget_locked(self) -> None:
        """Raise if either budget is already exhausted. Caller must hold `_lock`."""
        self._rollover_day_if_needed()

        if self._run_tokens >= self._budget.max_tokens_per_run:
            raise TokenBudgetExceeded(
                f"Per-run budget exhausted: {self._run_tokens}/{self._budget.max_tokens_per_run} tokens"
            )
        if self._day_tokens >= self._budget.max_tokens_per_day:
            raise TokenBudgetExceeded(
                f"Daily budget exhausted: {self._day_tokens}/{self._budget.max_tokens_per_day} tokens"
            )

    async def complete(
        self,
        system: str,
        user: str,
        model: str = "gpt-5-mini",
        temperature: float = 0.7,
        max_tokens: int | None = None,
        operation: str | None = None,
        cache_key: str | None = None,
    ) -> str:
        """Send a chat completion request.

        Args:
            operation: Named operation for per-call token limit lookup
                       (e.g. "filtering", "summarize", "takeaways", "chat",
                       "clustering"). Falls back to max_tokens, then default.

        Raises:
            TokenBudgetExceeded: If per-run or per-day budget is exhausted.
        """
        if cache_key and self._cache_store is not None:
            cached = await self._cache_store.get_llm_cache(cache_key)
            if cached is not None:
                self._cache_hits += 1
                return cached

        resolved_max = max_tokens or (
            self.max_tokens_for(operation) if operation else self._limits.default
        )
        async with self._lock:
            # Serialize billable calls so budget checks stay correct under concurrency.
            self._check_budget_locked()
            response = await self._client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                temperature=temperature,
                max_tokens=resolved_max,
            )

            total_tokens = 0
            if response.usage:
                total_tokens = response.usage.total_tokens
            self._track_usage_locked(total_tokens)

        choices = getattr(response, "choices", None)
        if not choices:
            raise ValueError("LLM response did not include any choices.")

        first_choice = choices[0]
        message = getattr(first_choice, "message", None)
        if message is None:
            raise ValueError("LLM response choice did not include a message.")

        content = getattr(message, "content", None)
        if content is None:
            raise ValueError("LLM response message content was empty.")

        result_text = content.strip()
        if cache_key and self._cache_store is not None and result_text:
            await self._cache_store.put_llm_cache(
                cache_key=cache_key,
                operation=operation or "generic",
                model=model,
                result_text=result_text,
            )

        return result_text

    async def close(self):
        await self._client.close()
