"""How hosted MCP search finds conversations, and says how it found them.

``search_conversations`` asks two indexes for every query: summary vectors
(meaning) and the keyword index over titles and overviews (exact words). Each
result says which of them, and whether its transcript holds the words
(``match_basis``), and the response names every index that could not be asked
(``search_coverage``). A summary hit is never presented as quoted evidence:
only ``match_snippets`` quote the transcript.

``search_transcripts`` finds literal words in saved transcripts without any
index, one bounded page of records per call, and returns the segment index of
each hit so the agent can read around it with ``get_conversation_by_id``
``offset``.
"""

from typing import Any, Dict, Iterable, List, Sequence, Tuple

SUMMARY = 'summary'
KEYWORD = 'keyword'
TRANSCRIPT = 'transcript'
MATCH_BASES = (SUMMARY, KEYWORD, TRANSCRIPT)

TRANSCRIPT_QUERY_MAX_CHARS = 200
TRANSCRIPT_SEARCH_DEFAULT_LIMIT = 10
TRANSCRIPT_SEARCH_MAX_LIMIT = 20
TRANSCRIPT_HITS_PER_CONVERSATION = 5
TRANSCRIPT_HIT_MAX_CHARS = 400
TRANSCRIPT_SCAN_SECONDS = 4.0
TRANSCRIPT_SCAN_DOCUMENTS = 50


def merge_search_ids(vector_ids: Sequence[str], keyword_ids: Sequence[str], limit: int) -> List[str]:
    """Rank ids both indexes found first, then alternate summary-only and keyword-only hits.

    Each index keeps its own order. Alternating means a page full of summary hits
    still leaves room for an exact title or overview match, and the reverse.
    """
    vector = list(dict.fromkeys(str(i) for i in vector_ids if str(i).strip()))
    keyword = list(dict.fromkeys(str(i) for i in keyword_ids if str(i).strip()))
    in_keyword = set(keyword)
    both = [cid for cid in vector if cid in in_keyword]
    in_both = set(both)
    only_vector = [cid for cid in vector if cid not in in_both]
    only_keyword = [cid for cid in keyword if cid not in in_both]
    merged = list(both)
    for index in range(max(len(only_vector), len(only_keyword))):
        merged.extend(group[index] for group in (only_vector, only_keyword) if index < len(group))
    return merged[: max(0, limit)]


def match_basis(cid: str, vector_ids: Iterable[str], keyword_ids: Iterable[str], has_snippets: bool) -> List[str]:
    found = {SUMMARY: cid in set(vector_ids), KEYWORD: cid in set(keyword_ids), TRANSCRIPT: has_snippets}
    return [basis for basis in MATCH_BASES if found[basis]]


def search_coverage(*, vectors_ok: bool, keyword_ok: bool) -> Tuple[str, List[str]]:
    """The indexes that answered, as a stable label plus the names of any that did not."""
    unavailable = [name for name, ok in (('summary_vectors', vectors_ok), ('keyword', keyword_ok)) if not ok]
    if not unavailable:
        return 'summary_vectors_and_keyword', []
    if len(unavailable) == 2:
        return 'none', unavailable
    return ('keyword_only' if not vectors_ok else 'summary_vectors_only'), unavailable


def add_segment_indexes(snippets: List[Dict[str, Any]], segments: Any) -> List[Dict[str, Any]]:
    """Give each snippet the segment index ``get_conversation_by_id`` ``offset`` reads from."""
    rows = [s for s in segments if isinstance(s, dict)] if isinstance(segments, list) else []
    index_of = {str(s['id']): i for i, s in enumerate(rows) if s.get('id') is not None}
    for snippet in snippets:
        sid = snippet.get('segment_id')
        # Legacy segments have no id: fall back to the matcher's position in the same dict list.
        position = snippet.pop('_position', None)
        snippet['segment_index'] = index_of.get(str(sid)) if sid is not None else position
    return snippets


SNIPPET_SEGMENT_INDEX_OUTPUT: Dict[str, Any] = {
    'type': ['integer', 'null'],
    'description': 'Read around this hit with get_conversation_by_id offset (a few segments earlier for context)',
}
MATCH_BASIS_OUTPUT: Dict[str, Any] = {
    'type': 'array',
    'items': {'type': 'string', 'enum': list(MATCH_BASES)},
    'description': 'summary: the summary is about the query (meaning, not quoted words). keyword: the title or '
    'overview has the words. transcript: match_snippets quote the words from the transcript.',
}
UNAVAILABLE_INDEXES_OUTPUT: Dict[str, Any] = {
    'type': 'array',
    'items': {'type': 'string'},
    'description': 'Indexes that could not be searched for this call; results may be missing',
}

SEARCH_TRANSCRIPTS_INPUT: Dict[str, Any] = {
    'type': 'object',
    'properties': {
        'query': {
            'type': 'string',
            'minLength': 1,
            'maxLength': TRANSCRIPT_QUERY_MAX_CHARS,
            'description': 'Literal words or a short phrase, as they would be said (not a question)',
        },
        'conversation_id': {
            'type': 'string',
            'description': 'Search only this whole conversation (no dates or cursor)',
        },
        'start_date': {'type': 'string', 'description': 'created_at on/after midnight in timezone (YYYY-MM-DD)'},
        'end_date': {'type': 'string', 'description': 'created_at through the end of this day (YYYY-MM-DD)'},
        'limit': {
            'type': 'integer',
            'description': 'Maximum conversations with hits to return',
            'default': TRANSCRIPT_SEARCH_DEFAULT_LIMIT,
            'minimum': 1,
            'maximum': TRANSCRIPT_SEARCH_MAX_LIMIT,
        },
        'cursor': {
            'type': 'string',
            'description': 'next_cursor from the previous call with the same query and dates (not with conversation_id)',
        },
    },
    'required': ['query'],
}
_HIT_OUTPUT: Dict[str, Any] = {
    'type': 'object',
    'properties': {
        'segment_index': SNIPPET_SEGMENT_INDEX_OUTPUT,
        'segment_id': {'type': ['string', 'null']},
        'start': {'type': ['number', 'null']},
        'end': {'type': ['number', 'null']},
        'speaker_key': {'type': 'string'},
        'speaker_label': {'type': 'string'},
        'text': {'type': 'string', 'description': 'The matching line, with the speaker'},
    },
}
SEARCH_TRANSCRIPTS_OUTPUT_FIELDS: Dict[str, Any] = {
    'matches': {
        'type': 'array',
        'items': {
            'type': 'object',
            'properties': {
                'conversation': {'type': 'object', 'description': 'id, title and times of the conversation'},
                'hits': {'type': 'array', 'items': _HIT_OUTPUT},
                'more_hits': {'type': 'boolean', 'description': 'The conversation has more hits than listed'},
            },
        },
    },
    'examined': {'type': 'integer', 'description': 'Conversations examined by this call'},
    'complete': {'type': 'boolean', 'description': 'True when the scan reached the end of the window (see unreadable)'},
    'unreadable': {'type': 'integer', 'description': 'Conversations that could not be read; coverage is partial'},
    'next_cursor': {'type': ['string', 'null']},
    'search_coverage': {'type': 'string'},
    'scanned_through': {
        'type': ['string', 'null'],
        'format': 'date-time',
        'description': 'When complete is false: created_at of the oldest conversation examined; older ones were '
        'not searched by this call',
    },
    'warning': {'type': 'string', 'description': 'Present when a partial scan found no match'},
}


# Sync-contract fragments of the hosted list/search schemas (kept here: registry.py is line-ratcheted).
_CREATED_BOUND = (
    'created_at {} in timezone (YYYY-MM-DD), or {} an exact ISO-8601 datetime (naive ones are read in timezone), '
    'inclusive'
)
CREATED_WINDOW_INPUT: Dict[str, Any] = {
    'start_date': {'type': 'string', 'description': _CREATED_BOUND.format('on/after midnight', 'on/after')},
    'end_date': {'type': 'string', 'description': _CREATED_BOUND.format('through the entire day', 'through')},
}
_TRUNCATED_BY_OUTPUT = {
    'type': 'string',
    'enum': ['response_budget'],
    'description': 'Present when the 120000-character response budget stopped the result early',
}
LIST_BUDGET_OUTPUT: Dict[str, Any] = {
    'effective_limit': {
        'type': 'integer',
        'description': 'Cards this page was sized for: limit, or the admitted count when truncated_by is response_budget',
    },
    'truncated_by': _TRUNCATED_BY_OUTPUT,
    'pending_ids': {
        'type': 'array',
        'items': {'type': 'string'},
        'description': 'ingested_since only: unfinished cards with no write for 30 minutes that this page passed. '
        'The feed will not redeliver them; re-check by id later (at most 20 per page).',
    },
}
SEARCH_BUDGET_OUTPUT: Dict[str, Any] = {
    'truncated_by': _TRUNCATED_BY_OUTPUT,
    'omitted_ids': {
        'type': 'array',
        'items': {'type': 'string'},
        'description': 'Ranked matches left out by the response budget; read them by id',
    },
}
SEARCH_CONVERSATIONS_OUTPUT: Dict[str, Any] = {
    **SEARCH_BUDGET_OUTPUT,
    'unmatched_query_words': {
        'type': 'array',
        'items': {'type': 'string'},
        'description': 'Query words that no returned conversation contains in its title, overview or transcript, named '
        'only when half or more of the words are missing or a missing one is a name. If the question depends on one, '
        'confirm the match or search again with a different word',
    },
}
KEYWORD_QUERY = (
    'Two to six distinctive words: names, places, products, the thing itself. Skip question words and dates. '
    'Matches words and common synonyms'
)
CARD_REVISION_OUTPUT: Dict[str, Any] = {
    'type': 'string',
    'description': 'Digest of the visible card content (title, overview, category, span, status). Changes when '
    'Omi rewrites the card; a held copy with a different revision is stale.',
}
SOURCE_STARTED_AT_OUTPUT: Dict[str, Any] = {
    'source_started_at': {
        'type': ['string', 'null'],
        'format': 'date-time',
        'description': 'Capture time of the source conversation; null when it has none or is gone',
    }
}
LIST_VISIBILITY_INPUT: Dict[str, Any] = {
    'include_hidden': {
        'type': 'boolean',
        'description': 'Also list cards Home hides (shown_on_home false). Default false, or true when kind is media '
        'or background, which Home always hides.',
    },
    'kind': {
        'type': 'string',
        'enum': ['conversation', 'voice_work', 'media', 'background'],
        'description': 'Only cards of this kind; cards without a stored kind are conversation. Page with cursor, '
        'not offset.',
    },
}
