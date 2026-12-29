"""Relevance-ranked keyword recall for search without vectors. No embedding, no model call.

A question goes in as typed. Typesense requires every word, drops words from the end until
something matches, and Omi's readers then sorted by date: "what did we say about X" ended up
returning the newest conversations containing "what". This module instead

1. keeps the words that carry meaning (:func:`plan_query`),
2. asks for the owner's documents that hold any of them or an everyday equivalent, documents
   holding all of them first, in one filter-only search (:func:`recall_documents`),
3. ranks the hits by how much of the question they cover, and returns nothing when they
   cover too little (:func:`rank_documents`). An empty answer is a retry prompt; a page of
   unrelated conversations is what a model turns into a confident wrong answer.
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, FrozenSet, Iterable, List, Mapping, Optional, Sequence, Tuple

from utils.retrieval.search_lexicon import GROUPS, PHRASES, RECALL_WORDS, STOPWORDS

MAX_QUERY_CHARS = 400
MAX_CONCEPTS = 8
# Candidates to rank. The same for every page, so pages cannot overlap.
MAX_POOL = 100
# Typesense works on a search for 30 s by default, long after the caller has gone, and index
# writes wait behind it. The node is shared, so every search says when to stop.
SEARCH_CUTOFF_MS = 2000
# For a plain, unranked search: just under the client's read timeout.
PLAIN_SEARCH_CUTOFF_MS = 4000

# How strongly each kind of match counts as evidence for a query word.
_EXACT, _PREFIX, _RELATED, _TYPO, _BROAD = 1.0, 0.8, 0.7, 0.6, 0.5
# How much of the question a word carries: a name most, a verb or adjective least.
_NAME_WEIGHT, _ACTION_WEIGHT = 2.0, 0.5
# General-dictionary words tried for one query word.
MAX_BROAD = 4
_TITLE_BONUS = 0.15
RARITY_BACKGROUND = 100
# A document must cover this share of the question, weighted by how rare each word is.
MIN_COVERAGE = 0.4
# And come this close to the best document.
MIN_SHARE_OF_BEST = 0.6

_WORD = re.compile(r'[^\W_]+')
_APOSTROPHE = re.compile(r"(?<=\w)['’](?:s\b)?")
# Scripts written without spaces: compare by substring, one run of ideographs or katakana at a time.
_UNSPACED = re.compile(r'[゠-ヿ㐀-鿿가-힯฀-๿]+')
_KANA = re.compile(r'[぀-ゟ]+')
# One short vowel, one consonant: English doubles that consonant before -ing and -ed, so an
# undoubled one lost an e ("noted" is note, never not). w, x and y never double ("played").
_LOST_E = re.compile(r'[^aeiou]*[aeiouy][^aeiouwxy]')


class LexicalRecallError(Exception):
    """The search was rejected."""

    status_code: int | str | None = None


class LexicalRecallTimeout(LexicalRecallError):
    """The index stopped at the search's time limit; what it found so far says nothing about the rest."""


def fold(text: str) -> str:
    if text.isascii():  # Same result, without a Python step per character of every candidate.
        return text.casefold()
    decomposed = unicodedata.normalize('NFKD', text)
    return unicodedata.normalize('NFC', ''.join(c for c in decomposed if not unicodedata.combining(c))).casefold()


def words(text: str) -> List[str]:
    if text.isascii():
        return _WORD.findall(_APOSTROPHE.sub(' ', text))
    out: List[str] = []
    for word in _WORD.findall(_APOSTROPHE.sub(' ', unicodedata.normalize('NFKC', text))):
        # Hiragana glues ideographs into one unsearchable run; the ideographs carry the meaning.
        out.extend(_KANA.sub(' ', word).split() if _UNSPACED.search(word) else [word])
    return out


@lru_cache(maxsize=8192)
def forms(word: str) -> FrozenSet[str]:
    """Base forms a folded word may stand for; two words match when their forms meet.

    Light English suffix stripping, never a dictionary. ``solving`` may come from ``solv`` or
    ``solve``, so both are kept; ``rating`` is only ``rate`` and never meets ``rat``.
    """
    if not word.isascii() or len(word) < 4:
        return frozenset({word})
    if word.endswith('ies') and len(word) > 4:
        return frozenset({word[:-3] + 'y'})
    for suffix in ('ing', 'ed'):
        base = word[: -len(suffix)]
        if word.endswith(suffix) and len(base) >= 3:
            if base[-1] == base[-2] and base[-1] not in 'aeiouls':
                return frozenset({base[:-1]})
            if _LOST_E.fullmatch(base):
                return frozenset({base + 'e'})
            return frozenset({base, base + 'e'})
    if word.endswith(('ses', 'xes', 'zes', 'ches', 'shes')):
        return frozenset({word[:-2], word[:-1]})
    if word.endswith('s') and not word.endswith('ss'):
        return frozenset({word[:-1]})
    return frozenset({word})


def _spellings(word: str) -> List[str]:
    """Every inflection that meets ``word``, for an engine that only looks up whole words.

    Looking up a prefix instead costs the engine more and finds no more. Words outside
    English inflect in ways :func:`forms` does not know, so those do go as a prefix.
    """
    if not word.isascii():
        return [f'{word}*']
    base = forms(word)
    out = [word]
    for form in sorted(base):
        stems = (form[:-1],) if form.endswith('e') else (form, form + form[-1])
        candidates = [form, f'{form}s', f'{form}es', f'{form[:-1]}ies']
        candidates += [f'{stem}{ending}' for stem in stems for ending in ('ing', 'ed')]
        out += [candidate for candidate in candidates if forms(candidate) & base]
    return list(dict.fromkeys(out))


def _related_index() -> Dict[str, Tuple[str, ...]]:
    index: Dict[str, Dict[str, None]] = {}
    for group in GROUPS:
        members = group.split()
        for member in members:
            for form in forms(member):
                others = (other for other in members if not forms(other) & forms(member))
                index.setdefault(form, {}).update(dict.fromkeys(others))
    return {key: tuple(value) for key, value in index.items()}


def _related(word_forms: FrozenSet[str]) -> Tuple[str, ...]:
    return tuple(dict.fromkeys(other for form in sorted(word_forms) for other in _RELATED_WORDS.get(form, ())))


_RELATED_WORDS = _related_index()
_STOP = frozenset(fold(word) for word in STOPWORDS)
_RECALL = frozenset(fold(word) for word in RECALL_WORDS)


@lru_cache(maxsize=1)
def _thesaurus() -> Tuple[Dict[str, Tuple[str, ...]], FrozenSet[str]]:
    """WordNet neighbours of a word, and the words used mostly as verbs, adjectives or adverbs."""
    related: Dict[str, Tuple[str, ...]] = {}
    actions = set()
    with (Path(__file__).parent / 'search_thesaurus.txt').open(encoding='ascii') as lines:
        for line in lines:
            if line.startswith('#'):
                continue
            word, *others = line.split()
            if word.startswith('*'):
                word = word[1:]
                actions.add(word)
            related[word] = tuple(others)
    return related, frozenset(actions)


def _broad(word: str, word_forms: FrozenSet[str], related: Tuple[str, ...]) -> Tuple[str, ...]:
    table = _thesaurus()[0]
    others = next((table[form] for form in (word, *sorted(word_forms)) if table.get(form)), ())
    usable = [
        other
        for other in others
        if other not in related and other not in _STOP and other not in _RECALL and not forms(other) & word_forms
    ]
    return tuple(usable[:MAX_BROAD])


@dataclass(frozen=True)
class Concept:
    """One meaningful query word and the everyday words that count as weaker evidence of it."""

    word: str  # as typed, for the engine
    key: str  # folded, for scoring
    forms: FrozenSet[str]
    related: Tuple[str, ...]
    broad: Tuple[str, ...] = ()  # from the general dictionary: weaker still
    name: bool = False  # capitalised inside the question
    weight: float = 1.0


@dataclass(frozen=True)
class QueryPlan:
    concepts: Tuple[Concept, ...]

    def __bool__(self) -> bool:
        return bool(self.concepts)

    def _clauses(self, fields: Sequence[str]) -> List[str]:
        """Per query word, a filter for documents that hold it or an equivalent in any field."""
        out: List[str] = []
        for concept in self.concepts:
            terms = [
                term for word in (concept.word.lower(), *concept.related, *concept.broad) for term in _spellings(word)
            ]
            # Words are letters and digits only (see ``words``), so none can add filter syntax.
            wanted = ','.join(dict.fromkeys(terms))
            out.append('(' + ' || '.join(f'{field}:[{wanted}]' for field in fields) + ')')
        return out

    def search(self, *, query_by: str, filter_by: str) -> Dict[str, Any]:
        """One search for documents that hold any query word, those that hold every word first.

        A filter only looks words up. Scoring text instead means typo and dropped-word passes
        over every owner's vocabulary, repeated for each search.
        """
        clauses = self._clauses(query_by.split(','))
        every = f'_eval([({" && ".join(clauses)}):1]):desc,' if len(clauses) > 1 else ''
        return {
            'q': '*',
            'filter_by': f'{filter_by} && ({" || ".join(clauses)})',
            'sort_by': f'{every}created_at:desc',
        }

    def typo_search(self, *, query_by: str, filter_by: str) -> Dict[str, Any]:
        """For a query no document matches as spelled: every word, allowing one typo each."""
        return {
            'q': ' '.join(concept.word for concept in self.concepts),
            'query_by': query_by,
            'filter_by': filter_by,
            'num_typos': 1,
            'sort_by': '_text_match:desc,created_at:desc',
        }


def plan_query(query: str, *, ignore: Iterable[str] = ()) -> QueryPlan:
    typed = words((query or '')[:MAX_QUERY_CHARS])
    opening = typed[0] if typed else ''
    folded = f" {fold(' '.join(typed))} "
    for phrase, replacement in PHRASES.items():
        if f' {phrase} ' in folded:  # Replaced word by word, so names elsewhere keep their capitals.
            parts = phrase.split()
            for at in reversed(range(len(typed) - len(parts) + 1)):
                if [fold(word) for word in typed[at : at + len(parts)]] == parts:
                    typed[at : at + len(parts)] = [replacement]
    skip = {fold(word) for word in ignore}
    candidates = [(word, fold(word)) for word in typed]
    meaningful = [
        (w, f)
        for w, f in candidates
        if f not in _STOP and f not in skip and (len(f) > 1 or f.isdigit() or _UNSPACED.search(f))
    ]
    # "our last conversation" is only recall words: keep them rather than search for nothing.
    chosen = [(w, f) for w, f in meaningful if f not in _RECALL] or meaningful
    concepts: Dict[str, Concept] = {}
    for word, folded_word in chosen:
        word_forms = forms(folded_word)
        if not any(word_forms & known.forms for known in concepts.values()):
            related = _related(word_forms)
            # The first word is capitalised in any question, so it says nothing.
            name = word[:1].isupper() and word != opening
            action = bool({folded_word, *word_forms} & _thesaurus()[1])
            weight = _NAME_WEIGHT if name else _ACTION_WEIGHT if action else 1.0
            broad = _broad(folded_word, word_forms, related)
            concepts[folded_word] = Concept(word, folded_word, word_forms, related, broad, name, weight)
    # A long question keeps its longest words; order stays as typed.
    kept = set(sorted(concepts, key=len, reverse=True)[:MAX_CONCEPTS])
    return QueryPlan(tuple(concept for key, concept in concepts.items() if key in kept))


@dataclass(frozen=True)
class Document:
    id: str
    title: str
    body: str
    created_at: float = 0.0


@dataclass(frozen=True)
class Ranked:
    id: str
    score: float


def _one_edit(a: str, b: str) -> bool:
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        wrong = [i for i, (x, y) in enumerate(zip(a, b)) if x != y]
        swapped = len(wrong) == 2 and wrong[1] == wrong[0] + 1
        return len(wrong) == 1 or (swapped and a[wrong[0]] == b[wrong[1]] and a[wrong[1]] == b[wrong[0]])
    short, long = sorted((a, b), key=len)
    return any(long[:i] + long[i + 1 :] == short for i in range(len(long)))


Tiers = Tuple[Tuple[float, FrozenSet[str]], ...]


def _tiers(concept: Concept, vocabulary: FrozenSet[str]) -> Tiers:
    """Which words of ``vocabulary`` are evidence of a query word, strongest kind first.

    Worked out once for all candidates together; each document then costs a few set lookups.
    """
    own, size = concept.key, len(concept.key)
    if _UNSPACED.search(own):
        return ((_EXACT, concept.forms),)
    prefix: FrozenSet[str] = frozenset()
    typo: FrozenSet[str] = frozenset()
    if size >= 5:
        prefix = frozenset(k for k in vocabulary if len(k) >= 5 and (k.startswith(own) or own.startswith(k)))
        typo = frozenset(k for k in vocabulary if -1 <= len(k) - size <= 1 and _one_edit(own, k))
    related = frozenset(form for word in concept.related for form in forms(word))
    broad = frozenset(form for word in concept.broad for form in forms(word))
    return ((_EXACT, concept.forms), (_PREFIX, prefix), (_RELATED, related), (_TYPO, typo), (_BROAD, broad))


def _evidence(concept: Concept, tiers: Tiers, keys: FrozenSet[str], text: str) -> float:
    for strength, accepted in tiers:
        if not accepted.isdisjoint(keys):
            return strength
    return _EXACT if concept.key in text and _UNSPACED.search(concept.key) else 0.0


def _keys(text: str) -> Tuple[FrozenSet[str], str]:
    folded = fold(text)
    return frozenset().union(*map(forms, set(words(folded)))), folded


def score_documents(plan: QueryPlan, documents: Sequence[Document]) -> List[float]:
    """Share of the question each document covers, 0..1 plus a small bonus for title hits.

    A word no document has still counts against every document, at the highest rarity. That
    is what separates "one shared word" from "about this".
    """
    if not plan or not documents:
        return [0.0] * len(documents)
    titles = [_keys(document.title) for document in documents]
    bodies = [_keys(document.body) for document in documents]
    vocabulary: FrozenSet[str] = frozenset().union(*(keys for keys, _ in (*titles, *bodies)))
    tiers = [(c, _tiers(c, vocabulary)) for c in plan.concepts]
    matches = [
        [(_evidence(c, t, *title), _evidence(c, t, *body)) for c, t in tiers] for title, body in zip(titles, bodies)
    ]
    # Candidates were fetched because they hold these words, so their own frequency makes a
    # rare word look common. Judge rarity against at least a background-sized collection.
    total = max(len(documents), RARITY_BACKGROUND)
    weights = []
    for index, concept in enumerate(plan.concepts):
        holding = sum(1 for row in matches if max(row[index]))
        rarity = math.log(1 + (total - holding + 0.5) / (holding + 0.5)) + 0.5
        weights.append(rarity * concept.weight)
    ceiling = sum(weights)
    return [
        sum(w * (max(title, body) + _TITLE_BONUS * title) for w, (title, body) in zip(weights, row)) / ceiling
        for row in matches
    ]


def rank_documents(plan: QueryPlan, documents: Sequence[Document]) -> List[Ranked]:
    """Best first, newest first on ties, without documents that cover too little of the question."""
    scored = list(zip(documents, score_documents(plan, documents)))
    best = max((score for _, score in scored), default=0.0)
    floor = max(MIN_COVERAGE, best * MIN_SHARE_OF_BEST)
    kept = [(document, score) for document, score in scored if score >= floor]
    kept.sort(key=lambda pair: (-round(pair[1], 6), -pair[0].created_at, pair[0].id))
    return [Ranked(document.id, min(1.0, score)) for document, score in kept]


def recall_documents(
    client: Any,
    collection: str,
    plan: QueryPlan,
    *,
    query_by: str,
    filter_by: str,
    include_fields: str,
) -> List[Dict[str, Any]]:
    """Raw candidate documents from one search, or from a second when nothing matches as spelled.

    ``filter_by`` carries the owner scope and is applied to both.
    """
    for search in (plan.search, plan.typo_search):
        # multi_search because a filter this long does not fit in a GET query string.
        request = {
            'collection': collection,
            'include_fields': include_fields,
            'per_page': MAX_POOL,
            'search_cutoff_ms': SEARCH_CUTOFF_MS,
            **search(query_by=query_by, filter_by=filter_by),
        }
        response = client.multi_search.perform({'searches': [request]}, {})
        results = response.get('results') if isinstance(response, Mapping) else None
        result = results[0] if results and isinstance(results[0], Mapping) else {}
        if result.get('search_cutoff'):  # Partial hits; with none at all the engine answers 408, which raises.
            raise LexicalRecallTimeout('search timed out in the index')
        if not isinstance(result.get('hits'), list):
            code = result.get('code')
            error = LexicalRecallError(f'search rejected code={code}')
            error.status_code = code
            raise error
        documents = [hit.get('document') for hit in result['hits'] if isinstance(hit, Mapping)]
        found = [document for document in documents if isinstance(document, dict) and document.get('id')]
        if found:
            return found
    return []


def missing_words(query: str, texts: Iterable[str]) -> List[str]:
    """Query words worth a warning that no text holds in any form, as typed.

    Results that share one word with a question look like an answer to it, so when half or more
    of its words are missing every one is named. When most are there, a missing one is usually
    just another way to say it: only a missing name is worth stopping for.
    """
    plan = plan_query(query)
    held = [_keys(text) for text in texts]
    vocabulary: FrozenSet[str] = frozenset().union(*(keys for keys, _ in held))
    spoken = ' '.join(text for _, text in held)
    missing = [c for c in plan.concepts if not _evidence(c, _tiers(c, vocabulary), vocabulary, spoken)]
    mostly_held = 2 * len(missing) < len(plan.concepts)
    return [c.word for c in missing if c.name or not mostly_held]


def conversation_missing_words(query: str, rows: Iterable[Mapping[str, Any]]) -> List[str]:
    """:func:`missing_words` over hydrated conversations: title, overview and transcript.

    Callers pass only rows the reader may see.
    """
    texts = []
    for row in rows:
        structured = row.get('structured')
        structured = structured if isinstance(structured, Mapping) else {}
        segments = row.get('transcript_segments')
        spoken = [str(s.get('text') or '') for s in segments or [] if isinstance(s, Mapping)]
        texts.append(' '.join([str(structured.get('title') or ''), str(structured.get('overview') or ''), *spoken]))
    return missing_words(query, texts) if texts else []


def keyword_result_header(query: str, count: int, missing: Sequence[str]) -> str:
    """What a keyword-only result is, and what it lacks, in the model's words."""
    header = (
        f"{count} conversations whose title or summary shares words with '{query}', best match first. "
        'A shared word does not mean the conversation answers the question; check before citing.'
    )
    if missing:
        listed = ', '.join(repr(word) for word in missing)
        header += (
            f'\nNot found in any of them: {listed}. Another word may have been used. If the question depends on '
            'one of these, confirm the match or search again with a different word before answering.'
        )
    return header


def spoken_phrase(query: str, segments: Any) -> Optional[str]:
    """The words of ``query`` as said in the transcript line that holds the most of them.

    A question is rarely spoken word for word, so quoting needs the words one line really has.
    Only the words themselves count, not synonyms, and a longer question needs at least two.
    """
    plan = plan_query(query)
    best: List[str] = []
    for segment in segments if isinstance(segments, list) else []:
        text = segment.get('text') if isinstance(segment, Mapping) else None
        if not isinstance(text, str) or not text:
            continue
        spoken = [(word, forms(fold(word))) for word in words(text)]
        held = [next((word for word, base in spoken if base & concept.forms), None) for concept in plan.concepts]
        said = [word for word in held if word]
        if len(said) > len(best):
            best = said
    return ' '.join(best) if len(best) >= min(2, len(plan.concepts) or 1) else None


def is_typesense_transient_error(exc: BaseException) -> bool:
    """Return True for transient Typesense transport/availability failures."""
    message = str(exc).lower()
    transient_markers = (
        'timed out',
        'timeout',
        'connection refused',
        'connection reset',
        'temporarily unavailable',
        'service unavailable',
    )
    if any(marker in message for marker in transient_markers):
        return True
    module = type(exc).__module__
    name = type(exc).__name__
    return module.endswith('exceptions') and name in {
        'Timeout',
        'ConnectTimeout',
        'ReadTimeout',
        'ConnectionError',
        'ServiceUnavailable',
    }
