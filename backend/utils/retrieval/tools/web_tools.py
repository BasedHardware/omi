"""
Tools for fetching content from specific URLs.
"""

import asyncio
import json
import re
import logging
from html.parser import HTMLParser
from typing import Any, Dict, List, Set, Tuple, cast
from urllib.parse import urlparse, urljoin

import httpx
from langchain_core.tools import tool  # type: ignore[reportUnknownVariableType]  # langchain @tool decorator partially typed

from utils.executors import page_dns_executor, run_blocking
from utils.http_client import UnsafeWebhookURLError, get_page_reader_client, pinned_stream, safe_request_targets
from utils.log_sanitizer import sanitize
from utils.retrieval.tools.integration_base import resolve_config_uid
from utils.webhook_delivery import DeliveryBlocked, DeliveryCheckUnavailable, delivery_check_for_attempt
from utils.model_text import UNTRUSTED_LEGEND, truncation_note, untrusted_block

logger = logging.getLogger(__name__)

# Containers only: a void tag such as <meta> has no end tag, so skipping on it would drop the rest of the page.
_SKIP_TAGS = {'script', 'style', 'noscript', 'head', 'svg', 'iframe', 'nav', 'footer'}
_BLOCK_TAGS = {'p', 'div', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'li', 'br', 'tr', 'blockquote', 'section', 'article'}
_MAX_CONTENT_CHARS = 8000
_MAX_BODY_BYTES = 512 * 1024  # cap before HTML parsing
_MAX_FETCH_SECONDS = 30  # whole fetch; the client's own timeout restarts with every chunk
_MAX_REDIRECTS = 5

_PARSEABLE_TYPES = ('text/html', 'text/plain', 'application/xhtml+xml', 'application/xml')

# Fields to surface from JSON-LD structured data (schema.org), in display order.
_JSON_LD_FIELDS = [
    ('name', 'Title'),
    ('headline', 'Headline'),
    ('uploadDate', 'Upload date'),
    ('datePublished', 'Published'),
    ('dateModified', 'Modified'),
    ('author', 'Author'),
    ('description', 'Description'),
    ('duration', 'Duration'),
]


def _format_web_page_content(url: str, text: str) -> str:
    """Keep page text visibly quoted and report any content cap."""
    shown_text = text[:_MAX_CONTENT_CHARS]
    result = f'Content from {url}:\n\n{untrusted_block("web page content", shown_text)}'
    if len(text) > _MAX_CONTENT_CHARS:
        result += "\n\n" + truncation_note(
            shown=_MAX_CONTENT_CHARS,
            total=len(text),
            unit="web-page characters",
            how_to_get_more="Ask for a specific section or fetch a narrower page excerpt.",
        )
    return f"{result}\n\n{UNTRUSTED_LEGEND}"


def _extract_meta_tags(html: str) -> str:
    """
    Extract page title, meta description, and Open Graph tags.
    These are set even on fully JS-rendered pages (needed for SEO/social sharing)
    and live inside <head>, which the HTML stripper skips entirely.
    """
    lines: List[str] = []
    seen: Set[str] = set()

    def add(label: str, value: str) -> None:
        value = value.strip()
        if value and label not in seen:
            seen.add(label)
            lines.append(f'{label}: {value}')

    title_m = re.search(r'<title[^>]*>(.*?)</title>', html, re.DOTALL | re.IGNORECASE)
    if title_m:
        add('Title', re.sub(r'<[^>]+>', '', title_m.group(1)))

    for m in re.finditer(r'<meta\s+([^>]+?)/?>', html, re.IGNORECASE):
        attrs = m.group(1)
        name_m = re.search(r'(?:name|property)=["\']([^"\']+)["\']', attrs, re.IGNORECASE)
        content_m = re.search(r'content=["\']([^"\']*)["\']', attrs, re.IGNORECASE)
        if not name_m or not content_m:
            continue
        name = name_m.group(1).lower().strip()
        content = content_m.group(1).strip()
        if not content:
            continue
        if name == 'description':
            add('Description', content)
        elif name == 'og:title':
            add('Title', content)
        elif name == 'og:description':
            add('Description', content)
        elif name == 'og:site_name':
            add('Site', content)
        elif name == 'og:type':
            add('Type', content)

    return '\n'.join(lines)


def _extract_json_ld(html: str) -> str:
    """
    Pull text from <script type="application/ld+json"> blocks.
    Many JS-rendered pages (YouTube, articles) embed their canonical metadata
    here even when the visible DOM is empty without JS execution.
    Returns a formatted multi-line string, or '' if nothing useful is found.
    """
    pattern = re.compile(
        r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', re.DOTALL | re.IGNORECASE
    )
    lines: List[str] = []
    for match in pattern.finditer(html):
        try:
            loaded: Any = json.loads(match.group(1))
        except (json.JSONDecodeError, ValueError):
            continue

        items: List[Any]
        if isinstance(loaded, list):
            items = cast(List[Any], loaded)
        else:
            items = [loaded]

        for item in items:
            if not isinstance(item, dict):
                continue
            entry: Dict[str, Any] = cast(Dict[str, Any], item)
            for key, label in _JSON_LD_FIELDS:
                val = entry.get(key)
                if not val:
                    continue
                if isinstance(val, dict):
                    vd: Dict[str, Any] = cast(Dict[str, Any], val)
                    val = vd.get('name') or vd.get('@id') or str(vd)
                elif isinstance(val, list):
                    vl: List[Any] = cast(List[Any], val)
                    parts: List[str] = []
                    for v in vl[:3]:
                        if isinstance(v, dict):
                            vdict: Dict[str, Any] = cast(Dict[str, Any], v)
                            parts.append(str(vdict.get('name', v)))
                        else:
                            parts.append(str(v))
                    val = ', '.join(parts)
                lines.append(f'{label}: {val}')

    return '\n'.join(lines)


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._skip_depth = 0
        self.chunks: List[str] = []

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag in _SKIP_TAGS:
            self._skip_depth += 1
        elif tag in _BLOCK_TAGS and self._skip_depth == 0 and self.chunks:
            self.chunks.append('\n')

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            text = data.strip()
            if text:
                self.chunks.append(text)


def _html_to_text(html: str) -> str:
    meta = _extract_meta_tags(html)
    structured = _extract_json_ld(html)

    parser = _TextExtractor()
    try:
        parser.feed(html)
    except Exception:
        pass
    body = ' '.join(parser.chunks)
    body = re.sub(r' \n ', '\n', body)
    body = re.sub(r'\n{3,}', '\n\n', body)
    body = body.strip()

    parts = [p for p in (meta, structured, body) if p]
    return '\n\n'.join(parts)


async def _fetch_page(url: str, headers: Dict[str, str]) -> Tuple[int, str, str]:
    """
    Fetch *url* with SSRF guard, manual redirect following, and a body-size cap.
    Every hop connects to the address that was checked, never to a second lookup.
    Returns (status_code, content_type, body_text).
    Raises ValueError on SSRF/redirect violations.
    """
    uid, _ = resolve_config_uid(None)
    if not uid:
        raise DeliveryCheckUnavailable()
    client = get_page_reader_client()
    for _ in range(_MAX_REDIRECTS + 1):
        if not url.startswith(('http://', 'https://')):
            raise ValueError('Redirect target must use http:// or https://')

        if not urlparse(url).hostname:
            raise ValueError('Invalid URL: no hostname')

        redirect_url = None
        status = 0
        content_type = ''
        body_text = ''

        try:
            page = str(httpx.URL(url))  # Puts an accented hostname in the ASCII form the Host header needs.
            targets = await run_blocking(page_dns_executor, safe_request_targets, page)
            async with pinned_stream(
                client, page, headers, targets, before_attempt=delivery_check_for_attempt(uid, 'page_read')
            ) as response:
                status = response.status_code
                content_type = response.headers.get('content-type', '')

                if status in (301, 302, 303, 307, 308):
                    location = response.headers.get('location', '')
                    redirect_url = urljoin(url, location)
                else:
                    cl_header = response.headers.get('content-length')
                    if cl_header and int(cl_header) > _MAX_BODY_BYTES:
                        return status, content_type, ''

                    chunks: List[bytes] = []
                    total = 0
                    async for chunk in response.aiter_bytes(chunk_size=8192):
                        total += len(chunk)
                        chunks.append(chunk)
                        if total >= _MAX_BODY_BYTES:
                            break

                    body_text = b''.join(chunks).decode('utf-8', errors='replace')
        except (UnsafeWebhookURLError, UnicodeError) as e:  # UnicodeError: a name DNS cannot encode
            raise ValueError('URL resolves to a private or reserved address') from e

        if redirect_url is not None:
            url = redirect_url
            continue

        return status, content_type, body_text

    raise ValueError('Too many redirects')


@tool
async def fetch_url_tool(url: str) -> str:
    """
    Fetch and read the content of a specific web page URL.

    Use this tool when:
    - The user shares a direct URL and asks you to read, summarize, or analyze it
    - The user says "check this link", "what does this page say", "summarize this article" with a URL
    - You need to read the actual content at a specific web address

    DO NOT use this tool for general web searches — use web_search instead.

    Args:
        url: The full URL to fetch (must start with http:// or https://)

    Returns:
        The readable text content of the page (up to 8000 characters)
    """
    logger.info(f"fetch_url_tool called - url: {sanitize(url)}")

    if not url.startswith(('http://', 'https://')):
        return 'Error: URL must start with http:// or https://'

    headers: Dict[str, str] = {
        'User-Agent': 'Mozilla/5.0 (compatible; Omi-AI-Bot/1.0)',
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,text/plain;q=0.8,*/*;q=0.7',
        'Accept-Language': 'en-US,en;q=0.5',
    }

    try:
        async with asyncio.timeout(_MAX_FETCH_SECONDS):
            status, content_type, body = await _fetch_page(url, headers)
    except (DeliveryBlocked, DeliveryCheckUnavailable):
        return 'The page reader is temporarily unavailable. Please try again shortly.'
    except ValueError as e:
        logger.warning(f"fetch_url_tool blocked - {sanitize(str(e))}")
        return f'Error: {sanitize(str(e))}'
    except Exception as e:
        logger.error(f"fetch_url_tool - error fetching {sanitize(url)}: {sanitize(str(e))}", exc_info=True)
        return 'Error: Failed to fetch the URL. Please verify the URL or try again later.'

    if status != 200:
        logger.warning(f"fetch_url_tool - HTTP {status} for {sanitize(url)}")
        return f'Error: Could not fetch page (HTTP {status})'

    if not any(t in content_type for t in _PARSEABLE_TYPES) and content_type:
        return f"Error: Unsupported content type '{content_type}'. Only HTML and plain text pages can be read."

    if not body:
        return 'Error: Page appears to be empty or too large to read.'

    text = _html_to_text(body)
    if not text:
        return 'Error: Page has no readable text content.'

    logger.info(f"fetch_url_tool - fetched {min(len(text), _MAX_CONTENT_CHARS)} chars from {sanitize(url)}")
    return _format_web_page_content(url, text)
