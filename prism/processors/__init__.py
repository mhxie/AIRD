"""Pluggable processing templates for articles."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from ..config import LLMClient
from ..models import Article, ProcessedResult


@runtime_checkable
class Processor(Protocol):
    """Protocol for article processors."""

    name: str

    async def process(
        self,
        article: Article,
        llm: LLMClient,
        model: str = ...,
        language: str = ...,
    ) -> ProcessedResult: ...


class ProcessorRegistry:
    """Discovers and manages processors."""

    def __init__(self) -> None:
        self._processors: dict[str, Processor] = {}

    def register(self, processor: Processor) -> None:
        self._processors[processor.name] = processor

    def get(self, name: str) -> Processor:
        if name not in self._processors:
            raise KeyError(f"Processor '{name}' not found. Available: {self.list_all()}")
        return self._processors[name]

    def list_all(self) -> list[str]:
        return list(self._processors.keys())


def create_default_registry() -> ProcessorRegistry:
    """Create a registry with all built-in processors."""
    from .summarize import SummarizeProcessor
    from .takeaways import TakeawaysProcessor

    registry = ProcessorRegistry()
    registry.register(SummarizeProcessor())
    registry.register(TakeawaysProcessor())
    return registry
