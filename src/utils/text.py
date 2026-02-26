from __future__ import annotations

import html
import re


def escape_html(text: str) -> str:
    """Escape text for Telegram HTML, preserving allowed tags."""
    allowed_tags = {"b", "i", "u", "s", "a", "code", "pre", "blockquote"}
    tag_pattern = re.compile(r"<(/?)(\w+)([^>]*)>")

    parts = []
    last_end = 0
    for m in tag_pattern.finditer(text):
        parts.append(html.escape(text[last_end : m.start()]))
        tag_name = m.group(2).lower()
        if tag_name in allowed_tags:
            parts.append(m.group(0))
        else:
            parts.append(html.escape(m.group(0)))
        last_end = m.end()
    parts.append(html.escape(text[last_end:]))
    return "".join(parts)


def truncate(text: str, max_length: int = 4096) -> str:
    """Truncate text to max_length, adding ellipsis if needed."""
    if len(text) <= max_length:
        return text
    return text[: max_length - 3] + "..."


def format_post_preview(title: str | None, content: str, post_id: int) -> str:
    """Format a post for admin preview."""
    lines = []
    if title:
        lines.append(f"<b>{title}</b>")
        lines.append("")
    lines.append(content)
    lines.append("")
    lines.append(f"<i>Post ID: {post_id}</i>")
    return "\n".join(lines)


def strip_html(text: str) -> str:
    """Remove all HTML tags from text."""
    return re.sub(r"<[^>]+>", "", text)
