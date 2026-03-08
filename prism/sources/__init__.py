"""Pluggable source adapters for fetching articles."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from ..models import Article


@runtime_checkable
class SourceAdapter(Protocol):
    """Protocol for source adapters."""

    name: str

    async def fetch(self, config: dict) -> list[Article]: ...
