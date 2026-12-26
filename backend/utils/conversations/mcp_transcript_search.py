"""Transcript evidence for conversation search (MCP #6621 + in-app find/play).

Conversation indexes (Typesense title/overview, summary vectors) miss phrases that
live only in transcript segments. This module:

1. Uses summary vectors for MCP search and can merge legacy chunk hits in chat tools.
2. Builds grep-style transcript snippets from hydrated Firestore segments (with
   start/end for client seek-to-moment).
New transcript chunks are no longer indexed. Snippet extraction still runs on
returned conversations so clients get evidence for summary and keyword hits.
"""

from __future__ import annotations

import asyncio
import logging
import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence, Tuple

from models.transcript_segment import legacy_conversation_segment_id
from utils.conversations.transcript_chunks import build_transcript_chunks
from utils.executors import db_executor, run_blocking
from utils.log_sanitizer import sanitize
from utils.model_text import DisplayClock, truncation_note
from utils.observability.fallback import record_fallback
from utils.other.list_budget import ListReadBudget, ListReadBudgetExhausted
from utils.speakers.display import display_participants

logger = logging.getLogger(__name__)

# Letters/digits in any script (not ASCII-only) so multi-term non-English queries
# can still extract lexical snippets after a semantic transcript hit.
_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)
_MAX_SNIPPET_CHARS = 2000

TRANSCRIPT_EMBED_TIMEOUT_SECONDS = 5.0
TRANSCRIPT_CHUNK_TIMEOUT_SECONDS = 5.0
TRANSCRIPT_SEARCH_TIMEOUT_SECONDS = 8.0


@dataclass(frozen=True)
class ChatTranscriptSearch:
    """Bounded transcript candidates and whether the chunk index was queried."""

    rows: List[Dict[str, Any]]
    searched: bool

    @property
    def conversation_ids(self) -> List[str]:
        return merge_summary_and_transcript_ids(
            [str(row['conversation_id']) for row in self.rows if row.get('conversation_id')], [], len(self.rows)
        )


def merge_chat_conversation_ids(
    keyword_ids: Sequence[str], transcript_ids: Sequence[str], vector_ids: Sequence[str], limit: int
) -> List[str]:
    """Preserve exact keyword rank while reserving space for transcript and summary evidence."""
    limit = max(1, min(limit, 20))
    cap = limit * 2
    merged = list(dict.fromkeys(keyword_ids))[:limit]
    vector_reserve = min(len(vector_ids), max(1, (limit + 1) // 2))
    transcript_budget = min(limit, max(0, cap - len(merged) - vector_reserve))
    merged = merge_summary_and_transcript_ids(merged, transcript_ids[:transcript_budget], cap)
    merged = merge_summary_and_transcript_ids(merged, vector_ids, cap)
    return merge_summary_and_transcript_ids(merged, transcript_ids[transcript_budget:], cap)


def search_chat_transcript_chunks(
    uid: str,
    query: str,
    *,
    limit: int,
    starts_at: Optional[int],
    ends_at: Optional[int],
    query_vector: Optional[List[float]],
    index_available: bool,
    search_transcript_chunks: Callable[..., Any],
) -> ChatTranscriptSearch:
    """Search the optional chunk index without making summary retrieval fail."""
    if not index_available or not query_vector or not query.strip():
        return ChatTranscriptSearch([], False)
    try:
        rows = search_transcript_chunks(
            uid,
            query,
            limit=min(max(limit * 3, limit), 60),
            starts_at=starts_at,
            ends_at=ends_at,
            query_vector=query_vector,
            timeout_seconds=TRANSCRIPT_CHUNK_TIMEOUT_SECONDS,
        )
    except Exception as exc:  # noqa: BLE001 - optional index must not break chat
        logger.warning('chat transcript search failed uid=%s: %s', uid, sanitize(str(exc)))
        record_fallback(
            component='other',
            from_mode='none',
            to_mode='none',
            reason='other',
            outcome='degraded',
            log=logger,
        )
        return ChatTranscriptSearch([], False)
    return ChatTranscriptSearch(
        [row for row in rows if isinstance(row, dict) and row.get('conversation_id')] if isinstance(rows, list) else [],
        True,
    )


def chat_transcript_excerpts(
    conversations: Sequence[Dict[str, Any]],
    search: ChatTranscriptSearch,
    *,
    max_excerpts: int = 5,
    max_chars: int = 1200,
    clock: DisplayClock = DisplayClock.utc(),
) -> Dict[str, str]:
    """Rebuild only authorized, non-discarded chunk hits from hydrated conversations."""
    allowed = {
        str(conv['id']): conv
        for conv in conversations
        if conv.get('id') and not conv.get('is_locked') and not conv.get('discarded')
    }
    excerpts: Dict[str, str] = {}
    chunks_by_id: Dict[str, Dict[int, str]] = {}
    for row in search.rows:
        cid = str(row['conversation_id'])
        chunk_index = row.get('chunk_index')
        if cid not in allowed or cid in excerpts or not isinstance(chunk_index, int) or chunk_index < 0:
            continue
        if cid not in chunks_by_id:
            conv = allowed[cid]
            # Chunk windows depend on segment count, not text length. Adding refs
            # here preserves indexed chunk positions and leaves embedding text unchanged.
            segments = [
                (
                    {
                        **segment,
                        'text': f"#{segment.get('id') or legacy_conversation_segment_id(cid, index)} {segment['text']}",
                    }
                    if (segment.get('text') or '').strip()
                    else segment
                )
                for index, segment in enumerate(conv.get('transcript_segments') or [])
            ]
            chunks_by_id[cid] = {
                chunk['chunk_index']: chunk['text']
                for chunk in build_transcript_chunks(
                    segments,
                    conv.get('started_at') or conv.get('created_at'),
                    clock=clock,
                    finished_at=conv.get('finished_at'),
                )
            }
        excerpt = chunks_by_id[cid].get(chunk_index)
        if excerpt:
            clipped = excerpt[:max_chars]
            note = truncation_note(
                shown=len(clipped),
                total=len(excerpt),
                unit='characters of this transcript excerpt',
                how_to_get_more='Request the conversation transcript with a higher max_transcript_segments limit.',
            )
            excerpts[cid] = clipped + (f'\n{note}' if note else '')
            if len(excerpts) >= max_excerpts:
                break
    return excerpts


def chat_transcript_coverage_note(searched: bool) -> str:
    if searched:
        return 'Search covered conversation titles/summaries and indexed transcript excerpts; older or unindexed transcripts may still contain the detail.'
    return 'Transcript text was not searched because its index was unavailable; title/summary search cannot establish that a detail is absent.'


def _normalize_text(value: str) -> str:
    return unicodedata.normalize("NFKC", value or "").casefold()


def _query_terms(query: str) -> List[str]:
    return [t for t in _TOKEN_RE.findall(_normalize_text(query)) if len(t) >= 2]


def _short_terms(query_norm: str) -> List[str]:
    return [t for t in _TOKEN_RE.findall(query_norm) if len(t) < 2]


def _segment_matches(text: str, query_norm: str, terms: Sequence[str]) -> bool:
    hay = _normalize_text(text)
    if not hay:
        return False
    if query_norm and query_norm in hay:
        return True
    # One-character words ("Series A", "plan B") are too short to substring-match,
    # but a query that names one must not match a segment without it as a word.
    short = _short_terms(query_norm)
    if short and not set(short) <= set(_TOKEN_RE.findall(hay)):
        return False
    # Prefer multi-term: require every token when the query has 2+ terms so
    # "budget review" does not match every segment that merely says "review".
    if len(terms) >= 2:
        return all(t in hay for t in terms)
    return bool(terms) and terms[0] in hay


def _all_terms_span(text: str, terms: Sequence[str]) -> Optional[Tuple[int, int]]:
    """Shortest ``[start, end)`` of ``text`` containing every term, or None."""
    hits = sorted(
        (pos, i, pos + len(term)) for i, term in enumerate(dict.fromkeys(terms)) for pos in _occurrences(text, term)
    )
    need = len(dict.fromkeys(terms))
    best: Optional[Tuple[int, int]] = None
    counts: Dict[int, int] = {}
    left = 0
    for right in range(len(hits)):
        counts[hits[right][1]] = counts.get(hits[right][1], 0) + 1
        while len(counts) == need:
            end = max(h[2] for h in hits[left : right + 1])
            if best is None or end - hits[left][0] < best[1] - best[0]:
                best = (hits[left][0], end)
            term_index = hits[left][1]
            counts[term_index] -= 1
            if not counts[term_index]:
                del counts[term_index]
            left += 1
    return best


def _occurrences(text: str, term: str, cap: int = 64) -> List[int]:
    found: List[int] = []
    at = text.find(term)
    while at >= 0 and len(found) < cap:
        found.append(at)
        at = text.find(term, at + 1)
    return found


def _seconds_to_ms(value: Any) -> Optional[int]:
    if value is None:
        return None
    try:
        return int(float(value) * 1000)
    except (TypeError, ValueError):
        return None


def _as_segment_dicts(segments: Sequence[Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for s in segments:
        if isinstance(s, dict):
            out.append(s)
    return out


def build_transcript_match_snippets(
    segments: Sequence[Any],
    query: str,
    *,
    context_neighbors: int = 1,
    max_snippets: int = 3,
    max_chars: int = _MAX_SNIPPET_CHARS,
    center_match: bool = False,
    with_position: bool = False,
) -> List[Dict[str, Any]]:
    """Return grep-style transcript snippets for segments matching ``query``.

    Each snippet includes surrounding neighbor lines (``context_neighbors``),
    segment id when present, and start/end in both seconds and milliseconds.
    """
    query_norm = _normalize_text((query or "").strip())
    terms = _query_terms(query)
    if not query_norm and not terms:
        return []

    segs = _as_segment_dicts(segments)
    if not segs:
        return []

    match_idxs = [i for i, seg in enumerate(segs) if _segment_matches(str(seg.get("text") or ""), query_norm, terms)]
    if not match_idxs:
        return []

    snippets: List[Dict[str, Any]] = []
    used_centers: set[int] = set()
    display = display_participants(segs, owner_name='You')
    for center in match_idxs:
        if len(snippets) >= max_snippets:
            break
        if center in used_centers:
            continue
        lo = max(0, center - max(0, context_neighbors))
        hi = min(len(segs), center + max(0, context_neighbors) + 1)
        window = segs[lo:hi]
        lines: List[str] = []
        line_offset = center_line_start = center_offset = 0
        center_text = ''
        for index, seg in enumerate(window, start=lo):
            text = (seg.get("text") or "").strip()
            if not text:
                continue
            prefix = f"{display.label(seg)}: "
            line = f"{prefix}{text}"
            if index == center:
                center_line_start, center_offset, center_text = line_offset, line_offset + len(prefix), text
            lines.append(line)
            line_offset += len(line) + 1
        if not lines:
            continue

        hit = segs[center]
        start = hit.get("start")
        end = hit.get("end")
        try:
            start_f = float(start) if start is not None else None
        except (TypeError, ValueError):
            start_f = None
        try:
            end_f = float(end) if end is not None else None
        except (TypeError, ValueError):
            end_f = None

        snippet_text = "\n".join(lines)
        clip_start, clip_end = 0, len(snippet_text)
        max_chars = max(1, min(max_chars, _MAX_SNIPPET_CHARS))
        if len(snippet_text) > max_chars:
            if center_match and max_chars > 6:
                normalized = _normalize_text(center_text)
                width = max_chars - 6
                lead = width // 3
                at = normalized.find(query_norm) if query_norm else -1
                if at < 0:
                    span = _all_terms_span(normalized, terms) if len(terms) >= 2 else None
                    if span is not None:
                        # Start at the shortest stretch holding every word, leading in less if it is long.
                        at, lead = span[0], min(lead, max(0, width - (span[1] - span[0])))
                    else:
                        locations = [normalized.find(term) for term in terms if term]
                        at = min((pos for pos in locations if pos >= 0), default=0)
                # Map the normalized match back to a raw-text window. Casefold
                # and NFKC can change length; never return normalized speech as
                # if it were the user's verbatim transcript.
                left, right = 0, len(center_text)
                while left < right:
                    mid = (left + right) // 2
                    if len(_normalize_text(center_text[:mid])) < at:
                        left = mid + 1
                    else:
                        right = mid
                clip_start = max(center_line_start, center_offset + left - lead)
                clip_end = min(len(snippet_text), clip_start + max_chars - 6)
                excerpt = snippet_text[clip_start:clip_end]
                snippet_text = ('...' if clip_start else '') + excerpt + ('...' if clip_end < len(snippet_text) else '')
            elif max_chars > 3:
                clip_end = max_chars - 3
                snippet_text = snippet_text[: max_chars - 3].rstrip() + "..."
            else:
                clip_end = max_chars
                snippet_text = snippet_text[:max_chars]
        if center_match:
            quoted_center = center_text[max(0, clip_start - center_offset) : max(0, clip_end - center_offset)]
            if not _segment_matches(quoted_center, query_norm, terms):
                continue
        used_centers.update(range(lo, hi))
        snippets.append(
            {
                "text": snippet_text,
                "segment_id": hit.get("id"),
                "start": start_f,
                "end": end_f,
                "start_ms": _seconds_to_ms(start_f),
                "end_ms": _seconds_to_ms(end_f),
                "speaker_id": None,
                "speaker_key": display.for_segment(hit).key,
                "speaker_label": display.label(hit),
                # The hit's list position, for segments stored without an id (opt-in; private key).
                **({"_position": center} if with_position else {}),
            }
        )
    return snippets


def merge_summary_and_transcript_ids(
    transcript_conversation_ids: Sequence[str],
    summary_vector_ids: Sequence[str],
    limit: int,
) -> List[str]:
    """Prefer transcript-chunk hits, then summary-vector hits; stable unique, capped."""
    limit = max(0, limit)
    out: List[str] = []
    seen: set[str] = set()
    for raw in list(transcript_conversation_ids) + list(summary_vector_ids):
        cid = str(raw).strip()
        if not cid or cid in seen:
            continue
        seen.add(cid)
        out.append(cid)
        if len(out) >= limit:
            break
    return out


async def search_transcript_conversation_ids(
    uid: str,
    query: str,
    *,
    limit: int,
    starts_at: Optional[int] = None,
    ends_at: Optional[int] = None,
    search_transcript_chunks: Callable[..., Any],
    embed_query: Callable[[str], Awaitable[List[float]]],
    budget: Optional[ListReadBudget] = None,
) -> List[str]:
    """Fail-open transcript-chunk → conversation ids (empty when index off / errors)."""
    limit = max(1, min(int(limit or 10), 250))
    if not (query or "").strip():
        return []
    transcript_ids: List[str] = []
    if budget is not None:
        try:
            budget.check()
        except ListReadBudgetExhausted:
            logger.debug('conversation search: transcript branch skipped at request deadline')
            return []
        search_timeout = min(TRANSCRIPT_SEARCH_TIMEOUT_SECONDS, budget.remaining_seconds)
    else:
        search_timeout = TRANSCRIPT_SEARCH_TIMEOUT_SECONDS
    try:
        async with asyncio.timeout(search_timeout):
            embed_timeout = (
                min(TRANSCRIPT_EMBED_TIMEOUT_SECONDS, budget.remaining_seconds)
                if budget
                else TRANSCRIPT_EMBED_TIMEOUT_SECONDS
            )
            vector = await asyncio.wait_for(embed_query(query), timeout=embed_timeout)
            # Over-fetch chunks so multiple hits in one conversation still leave room for others.
            chunk_limit = min(max(limit * 3, limit), 60)
            if budget is not None:
                budget.check()
            chunk_timeout = (
                min(TRANSCRIPT_CHUNK_TIMEOUT_SECONDS, budget.remaining_seconds)
                if budget
                else TRANSCRIPT_CHUNK_TIMEOUT_SECONDS
            )
            rows_raw: Any = await asyncio.wait_for(
                run_blocking(
                    db_executor,
                    search_transcript_chunks,
                    uid,
                    query,
                    limit=chunk_limit,
                    starts_at=starts_at,
                    ends_at=ends_at,
                    query_vector=vector,
                    timeout_seconds=chunk_timeout,
                ),
                timeout=chunk_timeout,
            )
        rows: List[Any] = rows_raw if isinstance(rows_raw, list) else []
        for row in rows:
            if not isinstance(row, dict):
                continue
            cid = row.get("conversation_id")
            if cid:
                transcript_ids.append(str(cid))
    except Exception as e:  # noqa: BLE001 - transcript index is optional / best-effort
        logger.warning(
            "conversation search: transcript chunk search failed uid=%s: %s",
            uid,
            sanitize(str(e)),
        )
        record_fallback(
            component='other',
            from_mode='none',
            to_mode='none',
            reason='other',
            outcome='degraded',
            log=logger,
        )
    return merge_summary_and_transcript_ids(transcript_ids, [], limit)


def resolve_mcp_conversation_search_ids(
    uid: str,
    query: str,
    *,
    limit: int,
    starts_at: Optional[int] = None,
    ends_at: Optional[int] = None,
    query_vectors: Callable[..., List[str]],
    embed_query: Optional[Callable[[str], List[float]]] = None,
) -> List[str]:
    """Search summary vectors; transcript snippets are rebuilt after hydration."""
    limit = max(1, min(int(limit or 10), 250))
    shared_vector: Optional[List[float]] = embed_query(query) if embed_query is not None else None
    if embed_query is not None and not shared_vector:
        return []
    vector_kw: Dict[str, Any] = {"query_vector": shared_vector} if shared_vector is not None else {}
    return query_vectors(query, uid, starts_at=starts_at, ends_at=ends_at, k=limit, **vector_kw) or []


def merge_typesense_page_with_transcript_hits(
    typesense_ids: Sequence[str],
    transcript_ids: Sequence[str],
    *,
    page: int,
    per_page: int,
) -> List[str]:
    """On page 1, prefer spoken-word (transcript) hits, then Typesense title/overview.

    Later pages keep Typesense order only so pagination stays stable without a
    shared cursor across two indexes. Page 2 starts at the next Typesense page,
    so a page-1 Typesense hit left out here would never be listed: transcript-only
    hits take only the slots this page's Typesense hits leave under ``per_page``.
    """
    page = max(1, int(page or 1))
    per_page = max(1, min(int(per_page or 10), 250))
    if page > 1:
        return [str(x) for x in typesense_ids if str(x).strip()][:per_page]
    page_hits = merge_summary_and_transcript_ids(typesense_ids, [], per_page)
    room = per_page - len(page_hits)
    lead: List[str] = []
    for cid in merge_summary_and_transcript_ids(transcript_ids, [], len(transcript_ids)):
        if cid in page_hits:
            lead.append(cid)
        elif room > 0:
            lead.append(cid)
            room -= 1
    return merge_summary_and_transcript_ids(lead, page_hits, per_page)


def attach_match_snippets_to_conversations(
    conversations: Sequence[Any],
    query: str,
    *,
    max_chars: int = _MAX_SNIPPET_CHARS,
    with_position: bool = False,
) -> List[Dict[str, Any]]:
    """Copy conversations and attach ``match_snippets`` from transcript_segments."""
    enriched: List[Dict[str, Any]] = []
    for conv in conversations:
        if not isinstance(conv, dict):
            continue
        item = dict(conv)
        segments_raw = item.get("transcript_segments") or []
        segments: List[Any] = segments_raw if isinstance(segments_raw, list) else []
        item["match_snippets"] = build_transcript_match_snippets(
            segments, query, max_chars=max_chars, with_position=with_position
        )
        enriched.append(item)
    return enriched
