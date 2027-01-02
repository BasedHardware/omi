"""Safe HTML for notes-v2 overview markdown in share emails.

Notes v2 stores ``conversation.structured.overview`` as markdown. The share
email used to escape each line as plain text, so every external recipient saw
literal ``##`` and ``-``. This module renders a closed subset — headings,
paragraphs, bullet and numbered lists, bold, italic, and ``http(s)`` links —
without a third-party parser. Every text node is escaped first, so HTML from
the model never reaches the email.
"""

from __future__ import annotations

import re

_HEADING = re.compile(r'^(#{1,6})\s+(.+?)\s*$')
_LIST_ITEM = re.compile(r'^(\s*)(?:[-*+]|(\d+)\.)\s+(.+)$')
_LINK = re.compile(r'\[([^\]]+)\]\((https?://[^)\s]+)\)')
_BOLD = re.compile(r'\*\*(.+?)\*\*')
_ITALIC = re.compile(r'(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)')


def _escape_text(value: str) -> str:
    return value.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').replace('"', '&quot;')


def _inline(text: str) -> str:
    escaped = _escape_text(text)
    escaped = _LINK.sub(r'<a href="\2">\1</a>', escaped)
    escaped = _BOLD.sub(r'<strong>\1</strong>', escaped)
    return _ITALIC.sub(r'<em>\1</em>', escaped)


def _is_special(line: str) -> bool:
    return bool(_HEADING.match(line) or _LIST_ITEM.match(line))


def _list_html(items: list[tuple[int, str | None, str]], i: int) -> tuple[str, int]:
    """Render the list that starts at ``items[i]``; items indented two or more spaces deeper nest inside it."""
    indent, number, _ = items[i]
    tag = 'ol' if number else 'ul'
    start = f' start="{number}"' if number and number != '1' else ''
    rendered: list[str] = []
    while i < len(items) and indent <= items[i][0] < indent + 2 and bool(items[i][1]) == bool(number):
        body = _inline(items[i][2])
        i += 1
        while i < len(items) and items[i][0] >= indent + 2:
            nested, i = _list_html(items, i)
            body += nested
        rendered.append(f'<li>{body}</li>')
    return f'<{tag}{start}>' + ''.join(rendered) + f'</{tag}>', i


def overview_to_email_html(overview: str) -> str:
    """Render overview markdown to a safe HTML fragment for the share email."""
    if not overview:
        return ''
    parts: list[str] = []
    lines = overview.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        heading = _HEADING.match(line)
        if heading:
            level = len(heading.group(1))
            parts.append(f'<h{level}>{_inline(heading.group(2))}</h{level}>')
            i += 1
            continue
        if _LIST_ITEM.match(line):
            items: list[tuple[int, str | None, str]] = []
            while i < len(lines) and (item := _LIST_ITEM.match(lines[i])):
                items.append((len(item.group(1).expandtabs(4)), item.group(2), item.group(3)))
                i += 1
            at = 0
            while at < len(items):
                html, at = _list_html(items, at)
                parts.append(html)
            continue
        para = [line]
        i += 1
        while i < len(lines) and lines[i].strip() and not _is_special(lines[i]):
            para.append(lines[i])
            i += 1
        parts.append('<p>' + '<br>'.join(_inline(part) for part in para) + '</p>')
    return ''.join(parts)
