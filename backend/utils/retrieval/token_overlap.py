"""Bounded lexical ranking for Pinecone Exit fallbacks: no embedding, no provider call."""

import re
from typing import Callable, List, Literal, Sequence, Tuple, TypeVar

T = TypeVar('T')

_WORD = re.compile(r"\w+(?:['.-]\w+)*")
_STOP = frozenset(
    'a an and are as at be by for from has have i in is it its me my of on or our so that the this to was we were'
    ' will with you your'.split()
)
# Untrusted query text (a whole transcript for notes dedup) is clipped before tokenizing.
MAX_QUERY_CHARS = 8000


def tokens(text: object) -> frozenset[str]:
    if not isinstance(text, str):
        return frozenset()
    return frozenset(
        word for word in _WORD.findall(text[:MAX_QUERY_CHARS].casefold()) if word not in _STOP and len(word) > 1
    )


def rank_by_overlap(
    query: str,
    rows: Sequence[T],
    text_of: Callable[[T], object],
    *,
    limit: int,
    min_score: float = 0.0,
    min_shared: int = 1,
    coverage: Literal['row', 'query'] = 'query',
) -> List[Tuple[T, float]]:
    """Rank rows by shared terms.

    ``coverage='query'`` scores the share of query terms a row contains (search
    box). ``'row'`` scores the share of the row's own terms found in the query,
    which keeps a short task title comparable with a long transcript (dedup).
    Ties keep input order, so callers pass rows newest first and recency breaks ties.
    """
    query_tokens = tokens(query)
    if not query_tokens or limit <= 0:
        return []
    scored: List[Tuple[T, float]] = []
    for row in rows:
        row_tokens = tokens(text_of(row))
        shared = len(row_tokens & query_tokens)
        if not row_tokens or shared < min_shared:
            continue
        score = shared / len(row_tokens if coverage == 'row' else query_tokens)
        if score > 0 and score >= min_score:
            scored.append((row, score))
    scored.sort(key=lambda pair: pair[1], reverse=True)
    return scored[:limit]
