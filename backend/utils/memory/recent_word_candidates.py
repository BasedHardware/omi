"""Recently updated memories as search candidates, ranked by how many query words they hold.

Keyword and vector entries are written after the commit, so a memory can be
listed before either index has it. The same newest-updated scan the app's own
memory search pages through supplies those rows as candidate ids; the caller's
hydration decides what a search returns.

Bounds per call: ``RECENT_SCAN_LIMIT`` rows in at most ``len(_SCAN_PAGES)``
queries, ``RECENT_SCAN_SECONDS``, and ``_LINEAGE_READS`` more documents to
resolve merged duplicates among the rows that matched. Under ``newest_rows_only``
(conversation summaries) only the first page is read.
"""

import re
from datetime import datetime
from typing import Any, Dict, FrozenSet, List, Optional, Tuple

from models.product_memory import MemoryItem
from utils.client_device import DeviceScopeRequest
from utils.memory.atom_keyword_index import OWNER_WORDS
from utils.memory_search_coverage import mark_search_incomplete, searches_newest_rows_only
from utils.other.list_budget import ListReadBudget
from utils.retrieval.lexical_recall import Concept, fold, forms, plan_query, words

# Most accounts finish on the first page; the rest stop as soon as older rows cannot rank higher.
_SCAN_PAGES = (100, 400, 500)
RECENT_SCAN_LIMIT = sum(_SCAN_PAGES)
RECENT_SCAN_SECONDS = 3.0
_LINEAGE_READS = 200
# One word of three is a lead; one of four is a coincidence.
_MIN_SHARE = 1 / 3
_MIN_SHARE_OF_BEST = 0.6

# Scripts written without spaces between words, and Hangul, whose particles stick to the word.
_UNSPACED = re.compile(r'[぀-ヿ㐀-鿿가-힣]')
_KATAKANA_WORD = re.compile(r'[゠-ヿ]+')
_IDEOGRAPH = re.compile(r'[㐀-鿿]')
# What a question adds around its subject. With spaces these would be stop words.
_QUESTION_PARTS = re.compile(
    '什么时候|什麼時候|为什么|為什麼|在哪里|在哪裡|在哪儿|哪里|哪裡|哪儿|是什么|是什麼|什么|什麼|怎么|怎麼|'
    '是多少|多少|是谁|是誰|请问|請問|告诉|告訴|[的我你吗嗎呢]|'
    'なんですか|ですか|でしたか|ますか|ましたか|どこ|なに|いつ|だれ|教えて|'
    '무엇|어디|언제|누구|인가요|입니까|있나요'
)


def _query_terms(query: str) -> List[Tuple[Concept, Tuple[str, ...]]]:
    """Each query word, with the character pairs that stand for it where words are not spaced."""
    terms: List[Tuple[Concept, Tuple[str, ...]]] = []
    for concept in plan_query(_QUESTION_PARTS.sub(' ', query), ignore=OWNER_WORDS).concepts:
        key = concept.key
        if not _UNSPACED.search(key):
            terms.append((concept, ()))
        elif len(key) <= 2 or _KATAKANA_WORD.fullmatch(key):
            if len(key) > 1 or _IDEOGRAPH.search(key):
                terms.append((concept, (key,)))
        else:
            pairs = dict.fromkeys(key[at : at + 2] for at in range(len(key) - 1))
            terms.append((concept, tuple(pairs)))
    return terms


def _share_of_words(terms: List[Tuple[Concept, Tuple[str, ...]]], content: str) -> float:
    folded = fold(content)
    held: FrozenSet[str] = frozenset().union(*map(forms, set(words(folded))))
    credit = 0.0
    for concept, pairs in terms:
        if pairs:
            credit += sum(pair in folded for pair in pairs) / len(pairs)
        elif not concept.forms.isdisjoint(held):
            credit += 1.0
    return credit / len(terms)


def recent_word_memory_ids(
    uid: str,
    query: str,
    limit: int,
    db_client: Any,
    device_scope_request: Optional[DeviceScopeRequest] = None,
    budget: Optional[ListReadBudget] = None,
    as_of: Optional[datetime] = None,
) -> List[str]:
    """Ids of recently updated memories holding the most words of the query, newest first on ties."""
    from utils.memory import canonical_memory_adapter

    terms = _query_terms(query)
    if not terms:
        return []
    own_budget = budget is None  # A caller's budget is counted under the caller's route.
    if budget is None:
        budget = ListReadBudget.for_request(
            None,
            route='recent-memory-words',
            seconds=RECENT_SCAN_SECONDS,
            max_documents=RECENT_SCAN_LIMIT + _LINEAGE_READS,
        )
    shares: Dict[str, float] = {}

    def holds_enough(item: MemoryItem) -> bool:
        share = _share_of_words(terms, item.content or '')
        if share < _MIN_SHARE:
            return False
        shares[item.memory_id] = share
        return True

    found: List[str] = []
    cursor = None
    cut_short = True
    try:
        for page in _SCAN_PAGES[:1] if searches_newest_rows_only() else _SCAN_PAGES:
            slots, exhausted = canonical_memory_adapter.read_canonical_scan_page(
                uid,
                limit=page,
                start_after=cursor,
                db_client=db_client,
                device_scope_request=device_scope_request,
                budget=budget,
                as_of=as_of,
                item_filter=holds_enough,
            )
            found.extend(memory.id for memory, _cursor in slots if memory is not None)
            if exhausted or sum(shares[memory_id] >= 1.0 for memory_id in found) >= limit:
                cut_short = False
                break
            if len(slots) < page:  # Cut short inside a page, or rows without a usable position.
                break
            cursor = slots[-1][1]
    finally:
        if own_budget:
            budget.observe('truncated' if cut_short else 'complete')
    if cut_short:
        mark_search_incomplete()
    found.sort(key=lambda memory_id: -shares[memory_id])
    floor = shares[found[0]] * _MIN_SHARE_OF_BEST if found else 0.0
    return [memory_id for memory_id in found if shares[memory_id] >= floor][:limit]
