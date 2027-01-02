"""Offline stand-in for the subset of Typesense keyword search that Omi's readers use.

It models the documented behaviour that decides these results: every query token must
match some searched field, the last one as a prefix; typos (length >= 4: one, >= 7: two)
are tried only when no exact match exists; when nothing matches, tokens are dropped from
the right, then from the left, until something does; hits sort by the requested ``sort_by``. ``_text_match`` is approximated by
(tokens matched, fewer typos, best field weight), not Typesense's exact integer. Filters take
``&&``, ``||``, parentheses and ``field:[word, prefix*]``; ``_eval([(filter):1])`` sorts by one.

It is a model, not the engine. ``mcp_chat_search_eval --typesense-url`` runs the same
cases against a real server; the report quotes how far the two differ.
"""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from typing import Any, Dict, Iterable, List, Optional, Tuple

_WORD = re.compile(r'\w+', re.UNICODE)
_CLAUSE = re.compile(r'\s*([\w.]+)\s*:\s*(>=|<=|=)?\s*(\[[^]]*]|`[^`]*`|[^\s()&|]+)\s*')
_EVAL = re.compile(r'_eval\(\[\((.*)\):1]\):desc,')


def fold(text: str) -> str:
    decomposed = unicodedata.normalize('NFKD', text or '')
    return ''.join(ch for ch in decomposed if not unicodedata.combining(ch)).casefold()


def tokenize(text: str) -> List[str]:
    # Typesense drops symbols inside words ("don't" is indexed as "dont").
    return _WORD.findall(re.sub(r"['’$%.,-]", '', fold(text)))


@lru_cache(maxsize=None)
def _within(a: str, b: str, limit: int) -> Optional[int]:
    """Damerau-Levenshtein distance when it is at most ``limit``."""
    if abs(len(a) - len(b)) > limit:
        return None
    before: List[int] = []
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        current = [i]
        for j, cb in enumerate(b, start=1):
            cost = min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb))
            if i > 1 and j > 1 and ca == b[j - 2] and a[i - 2] == cb:
                cost = min(cost, before[j - 2] + 1)
            current.append(cost)
        before, previous = previous, current
    return previous[-1] if previous[-1] <= limit else None


def _match(token: str, words: Iterable[str], *, prefix: bool, max_typos: int) -> Optional[int]:
    allowed = min(max_typos, 0 if len(token) < 4 else 1 if len(token) < 7 else 2)
    best: Optional[int] = None
    for word in words:
        if word == token or (prefix and word.startswith(token)):
            return 0
        if allowed:
            distance = _within(token, word, allowed)
            if distance is None and prefix and len(word) > len(token):
                distance = _within(token, word[: len(token)], allowed)
            if distance is not None and (best is None or distance < best):
                best = distance
    return best


def _value(document: Dict[str, Any], path: str) -> Any:
    if path in document:
        return document[path]
    value: Any = document
    for part in path.split('.'):
        value = value.get(part) if isinstance(value, dict) else None
    return value


def _clause(document: Dict[str, Any], field: str, operator: Optional[str], raw: str) -> bool:
    value = _value(document, field)
    if operator in ('>=', '<='):
        return value is not None and (value >= int(raw) if operator == '>=' else value <= int(raw))
    if operator == '=':
        return str(value).lower() == raw.strip('`').lower()
    held = _tokens(str(value or ''))
    wanted = [term.strip() for term in raw.strip('[]').split(',')]
    exact = {fold(term) for term in wanted if not term.endswith('*')}
    starts = tuple(fold(term[:-1]) for term in wanted if term.endswith('*'))
    return any(word in exact or word.startswith(starts) for word in held)


@lru_cache(maxsize=None)
def _tokens(text: str) -> Tuple[str, ...]:
    return tuple(tokenize(text))


def _passes(document: Dict[str, Any], filter_by: str) -> bool:
    """Evaluate a filter; ``&&`` binds tighter than ``||``."""

    def either(at: int) -> Tuple[bool, int]:
        result, at = both(at)
        while filter_by.startswith('||', at):
            other, at = both(at + 2)
            result = result or other
        return result, at

    def both(at: int) -> Tuple[bool, int]:
        result, at = one(at)
        while filter_by.startswith('&&', at):
            other, at = one(at + 2)
            result = result and other
        return result, at

    def one(at: int) -> Tuple[bool, int]:
        while filter_by.startswith(' ', at):
            at += 1
        if filter_by.startswith('(', at):
            result, at = either(at + 1)
            if not filter_by.startswith(')', at):
                raise ValueError(f'unbalanced filter: {filter_by!r}')
            at += 1
            while filter_by.startswith(' ', at):
                at += 1
            return result, at
        parsed = _CLAUSE.match(filter_by, at)
        if parsed is None:
            raise ValueError(f'unsupported filter clause: {filter_by[at:]!r}')
        return _clause(document, *parsed.groups()), parsed.end()

    result, end = either(0)
    if end != len(filter_by):
        raise ValueError(f'unsupported filter: {filter_by[end:]!r}')
    return result


class SimulatedTypesense:
    """``client.collections[name].documents.search`` and ``client.multi_search.perform``."""

    def __init__(self, documents: Dict[str, List[Dict[str, Any]]]):
        self._documents = documents
        self.searches = 0
        self.requests = 0
        self.collections = self
        self.multi_search = self
        self._tokens: Dict[Tuple[int, str], List[str]] = {}
        self._distances: Dict[Tuple[str, int, str, bool, int], Optional[int]] = {}

    def __getitem__(self, name: str) -> Any:
        client = self

        class _Documents:
            def search(self, params: Dict[str, Any]) -> Dict[str, Any]:
                client.requests += 1
                return client._search(name, params)

        class _Collection:
            documents = _Documents()

        return _Collection()

    def perform(self, queries: Dict[str, Any], common: Dict[str, Any]) -> Dict[str, Any]:
        self.requests += 1
        return {'results': [self._search(q['collection'], {**common, **q}) for q in queries['searches']]}

    def _words(self, document: Dict[str, Any], field: str) -> List[str]:
        key = (id(document), field)
        if key not in self._tokens:
            self._tokens[key] = tokenize(str(_value(document, field) or ''))
        return self._tokens[key]

    def _search(self, name: str, params: Dict[str, Any]) -> Dict[str, Any]:
        self.searches += 1
        pool = [d for d in self._documents[name] if _passes(d, params['filter_by'])]
        if params['q'] == '*':
            sort_by = str(params['sort_by'])
            first = _EVAL.match(sort_by)
            if sort_by[first.end() if first else 0 :] != 'created_at:desc':
                raise ValueError(f'unsupported sort: {sort_by!r}')
            pool.sort(key=lambda d: (bool(first and _passes(d, first[1])), d['created_at']), reverse=True)
            size, page = int(params.get('per_page', 10)), int(params.get('page', 1))
            hits = [{'document': dict(d)} for d in pool[(page - 1) * size : page * size]]
            return {'found': len(pool), 'hits': hits}
        fields = [f.strip() for f in params['query_by'].split(',')]
        weights = [int(w) for w in str(params.get('query_by_weights') or '').split(',') if w.strip()]
        weights = weights or list(range(len(fields), 0, -1))
        max_typos = int(params.get('num_typos', 2))
        prefix = str(params.get('prefix', 'true')).lower() != 'false'
        drop_below = int(params.get('drop_tokens_threshold', 1))
        tokens = tokenize(params['q'])
        found: Dict[str, Tuple[Tuple[int, int, int], Dict[str, Any]]] = {}
        # Right-to-left first, then left-to-right: the order real Typesense 29 follows.
        attempts = [tokens] + [tokens[:n] for n in range(len(tokens) - 1, 0, -1)]
        attempts += [tokens[n:] for n in range(1, len(tokens))]
        for kept in attempts:
            for typos in range(max_typos + 1):
                for document in pool:
                    scored = self._score(document, kept, fields, weights, prefix=prefix, max_typos=typos)
                    if scored is not None:
                        found.setdefault(str(document['id']), (scored, document))
                if found:
                    break
            if len(found) >= max(1, drop_below):
                break
        hits = list(found.values())
        for clause in reversed(str(params.get('sort_by', '_text_match:desc')).split(',')):
            field, _, order = clause.strip().partition(':')
            hits.sort(
                key=lambda hit: hit[0] if field == '_text_match' else _value(hit[1], field), reverse=order != 'asc'
            )
        size, page = int(params.get('per_page', 10)), int(params.get('page', 1))
        window = hits[(page - 1) * size : page * size]
        return {'found': len(hits), 'hits': [{'document': dict(d)} for _, d in window]}

    def _score(
        self,
        document: Dict[str, Any],
        tokens: List[str],
        fields: List[str],
        weights: List[int],
        *,
        prefix: bool,
        max_typos: int,
    ) -> Optional[Tuple[int, int, int]]:
        typos = best_weight = 0
        for index, token in enumerate(tokens):
            best: Optional[Tuple[int, int]] = None
            for field, weight in zip(fields, weights):
                last = prefix and index == len(tokens) - 1
                key = (token, id(document), field, last, max_typos)
                if key not in self._distances:
                    self._distances[key] = _match(token, self._words(document, field), prefix=last, max_typos=max_typos)
                distance = self._distances[key]
                if distance is not None and (best is None or (distance, -weight) < best):
                    best = (distance, -weight)
            if best is None:
                return None
            typos += best[0]
            best_weight = max(best_weight, -best[1])
        return len(tokens), -typos, best_weight
