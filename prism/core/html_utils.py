"""HTML cleaning and image extraction utilities."""

from __future__ import annotations

import re

from bs4 import BeautifulSoup


def find_first_image(html_content: str) -> str | None:
    """Find the first image URL in HTML content."""
    img_urls = re.findall(r'<img[^>]+src="([^"]*)"', html_content)
    return img_urls[0] if img_urls else None


def clean_html_content(html_content: str) -> str:
    """Remove scripts, styles and extract clean text from HTML."""
    soup = BeautifulSoup(html_content, "lxml")

    for script_or_style in soup(["script", "style"]):
        script_or_style.decompose()

    text = soup.get_text()
    lines = (line.strip() for line in text.splitlines())
    chunks = (phrase.strip() for line in lines for phrase in line.split("  "))
    return "\n".join(chunk for chunk in chunks if chunk)
