"""Shared helpers for schedule parsing and validation."""

from __future__ import annotations


def parse_email_time(value: str) -> tuple[int, int]:
    """Parse an HH:MM 24-hour time string."""
    parts = value.split(":")
    if len(parts) != 2:
        raise ValueError("must use HH:MM format")

    hour = int(parts[0])
    minute = int(parts[1])

    if not (0 <= hour <= 23):
        raise ValueError("hour must be between 00 and 23")
    if not (0 <= minute <= 59):
        raise ValueError("minute must be between 00 and 59")

    return hour, minute
