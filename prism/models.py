"""Core data models for PRISM."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class Article(BaseModel):
    """An article fetched from a source."""

    id: Optional[int] = None
    title: str
    title_hash: str = ""
    link: str = ""
    source_url: str = ""
    source_type: str = "rss"
    published_at: str = ""
    fetched_at: Optional[datetime] = None
    content_raw: str = ""
    content_clean: str = ""
    image_url: Optional[str] = None
    status: str = "new"


class ProcessedResult(BaseModel):
    """Result from running a processor on an article."""

    id: Optional[int] = None
    article_id: int
    processor_name: str
    result_text: str
    language: str = ""
    model: str = ""
    created_at: Optional[datetime] = None


class TopicCluster(BaseModel):
    """A cluster of related articles."""

    id: Optional[int] = None
    name: str
    description: str = ""
    article_ids: list[int] = Field(default_factory=list)
    updated_at: Optional[datetime] = None


class InterestEntry(BaseModel):
    """A single interest topic with weight and provenance."""

    id: Optional[int] = None
    topic: str
    weight: float = 1.0  # 0.0 = ignore, 1.0 = normal, 2.0 = high priority
    source: str = "seed"  # seed (from config), learned, user
    reason: str = ""
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class ChatMessage(BaseModel):
    """A logged chat interaction."""

    id: Optional[int] = None
    role: str  # user, assistant
    content: str
    session_id: str = ""
    created_at: Optional[datetime] = None


class AgentLogEntry(BaseModel):
    """Log entry for agent actions."""

    agent: str
    action: str
    details: str = ""
