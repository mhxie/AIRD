"""Helpers for stable article identity and deduplication."""

from __future__ import annotations

from urllib.parse import urldefrag, urlsplit, urlunsplit

import xxhash


def normalize_url(url: str) -> str:
    """Normalize URLs for dedupe purposes."""
    if not url:
        return ""

    stripped, _fragment = urldefrag(url.strip())
    parts = urlsplit(stripped)
    scheme = parts.scheme.lower()
    netloc = parts.netloc.lower()
    path = parts.path.rstrip("/") or "/"
    return urlunsplit((scheme, netloc, path, parts.query, ""))


def make_article_hash(*parts: str) -> str:
    """Build a stable hash from the first non-empty identity parts."""
    cleaned = [part.strip() for part in parts if part and part.strip()]
    if not cleaned:
        return xxhash.xxh64("").hexdigest()
    return xxhash.xxh64("\0".join(cleaned)).hexdigest()
