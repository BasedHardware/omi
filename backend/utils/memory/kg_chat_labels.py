"""In-memory comparison of names on the graph relationships already authorized for chat."""

from collections import defaultdict
from contextlib import suppress
from typing import Any

from prometheus_client import Counter

from database.knowledge_graph import AssertionSources
from models.product_memory import MemoryItem
from utils.metric_collectors import reuse_or_create

_COUNTS = reuse_or_create(
    Counter, 'omi_chat_graph_comparison_total', 'Graph name comparison counts across chat tool requests', ['measure']
)


def observe_error() -> None:
    with suppress(Exception):
        _COUNTS.labels('error').inc()


def observe(before: int, after: int, kept: tuple[int, int, int], matched: bool) -> None:
    supported, named, retained = kept
    values = {
        'requests': 1,
        'nonempty': int(before > 0),
        'emptied': int(before > 0 and after == 0),
        'before': before,
        'after': after,
        'retained': retained,
        'no_assertion': before - supported,
        'no_name': supported - named,
        'no_path' if matched else 'no_match': named - retained,
    }
    try:
        for measure, count in values.items():
            _COUNTS.labels(measure).inc(count)
    except Exception:
        observe_error()


def _confirmed(label: str) -> bool:
    return bool(label.strip()) and not label.strip().casefold().startswith('person:')


def current_seeds(sources: AssertionSources, query: str) -> list[str]:
    term = (query or '').strip().lower()
    if not term:
        return []
    return sorted(
        {
            resolved[node['id']]
            for _, records, resolved in sources.values()
            for node in records['nodes']
            if _confirmed(node['label']) and term in node['label'].lower()
        }
    )


Link = tuple[str, str, str, tuple[str, ...]]
Row = dict[str, Any]
Origins = dict[tuple[frozenset[str], str, str], set[int]]


def current_graph(
    links: list[Link], sources: AssertionSources, visible: dict[str, MemoryItem]
) -> tuple[list[Row], list[Row], set[int], set[int], Origins]:
    # A map id can represent unrelated assertion endpoints after an alias
    # merge. It locates a link but never establishes the identity of a person.
    candidates: dict[str, dict[tuple[str, str, str], int]] = defaultdict(dict)
    for index, (src, dst, relation, mids) in enumerate(links):
        for mid in mids:
            candidates[mid][src, dst, relation] = index
            candidates[mid][dst, src, relation] = index

    names: dict[str, str] = {}
    edges: dict[tuple[str, str, str], dict[str, int]] = defaultdict(dict)
    supported: set[int] = set()
    for mid, (assertion, records, resolved) in sources.items():
        item = visible.get(mid)
        if (
            mid not in candidates
            or item is None
            or not item.graph_ready
            or item.graph_assertion_id != assertion.assertion_id
            or item.item_revision != assertion.item_revision
            or item.graph_plan_hash != assertion.graph_plan_hash
            or item.content_hash != assertion.content_hash
            or item.ledger_commit_id != assertion.commit_id
            or item.ledger_sequence != assertion.commit_sequence
        ):
            continue
        labels = {node['id']: node['label'] for node in records['nodes']}
        for edge in records['edges']:
            src, dst, relation = edge['source_id'], edge['target_id'], edge['label']
            index = candidates[mid].get((resolved[src], resolved[dst], relation))
            if index is None:
                continue
            supported.add(index)
            edges[src, dst, relation][mid] = index
            # Sources are in commit order. A bare reference cannot overwrite a confirmed name.
            for key in (src, dst):
                if _confirmed(labels[key]):
                    names[key] = labels[key]

    nodes = [{'id': key, 'label': label, 'aliases': []} for key, label in names.items()]
    current: list[Row] = []
    named: set[int] = set()
    origins: Origins = defaultdict(set)
    for (src, dst, relation), matches in edges.items():
        if src not in names or dst not in names:
            continue
        for mid, index in matches.items():
            named.add(index)
            origins[frozenset((src, dst)), relation, mid].add(index)
        current.append(
            {
                'id': str(len(current)),
                'source_id': src,
                'target_id': dst,
                'label': relation,
                'memory_ids': list(matches),
            }
        )
    return nodes, current, supported, named, origins
