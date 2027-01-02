"""Bounded read-only knowledge-graph traversal for universal memory (WS-N).

The KG is stored in Firestore (``users/{uid}/knowledge_nodes`` +
``knowledge_edges``) via ``database.knowledge_graph`` — there is no live Neo4j
backend in this repo. Traversal is bounded by hop, fan-out, and triple caps.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field, replace
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple, cast

from config import flag_evaluations
from database._client import db as default_db_client
from database import knowledge_graph as kg_db
from utils.memory.atom_keyword_index import is_indexable_long_term_atom
from utils.messaging.memory_privacy import channel_private_filter_active, is_channel_private_memory
from utils.memory.memory_system import (  # compatibility exports; never a gate
    MemorySystem as MemorySystem,
    resolve_memory_system as resolve_memory_system,
)
from models.product_memory import MemoryAccessPolicy, MemoryItem, is_default_access_eligible
from utils.memory.kg_chat_access import visible_citations
from utils.memory import kg_chat_labels
from utils.memory.product_memory_read_service import (
    MAX_PRODUCT_MEMORY_READ_LIMIT,
    fetch_authoritative_product_memory_items_by_ids,
)

logger = logging.getLogger(__name__)

GraphNode = Dict[str, Any]
GraphEdge = Dict[str, Any]
MemoryCitation = Dict[str, str]

# Q14 defaults — hop budget + fan-out + subgraph caps (long_term-only source).
MAX_TRAVERSAL_HOPS = int(os.environ.get("KG_TRAVERSAL_MAX_HOPS", "2"))
MAX_EDGES_PER_NODE = int(os.environ.get("KG_TRAVERSAL_MAX_EDGES_PER_NODE", "25"))
MAX_TRIPLES = int(os.environ.get("KG_TRAVERSAL_MAX_TRIPLES", "60"))


@dataclass(frozen=True)
class GraphTriple:
    source_id: str
    source_label: str
    relation: str
    target_id: str
    target_label: str
    memory_ids: Tuple[str, ...]
    hop_distance: int


def _empty_str_list() -> List[str]:
    return []


def _empty_triple_list() -> List[GraphTriple]:
    return []


def _empty_node_list() -> List[GraphNode]:
    return []


def _empty_citation_list() -> List[MemoryCitation]:
    return []


@dataclass
class TraversalResult:
    entity_query: str
    requested_hops: int
    effective_hops: int
    hops_capped: bool
    seed_node_ids: List[str] = field(default_factory=_empty_str_list)
    triples: List[GraphTriple] = field(default_factory=_empty_triple_list)
    nodes: List[GraphNode] = field(default_factory=_empty_node_list)
    memory_citations: List[MemoryCitation] = field(default_factory=_empty_citation_list)
    skipped_reason: Optional[str] = None


def user_allows_kg_traversal(uid: str, *, db_client: Any = None) -> bool:
    """Traversal is available to every valid authenticated account."""
    del db_client
    return bool(uid.strip())


def _graph_memory_items(uid: str, memory_ids: Iterable[str], *, db_client: Any) -> List[MemoryItem]:
    # Graph references are candidates, not authority. Fetch only referenced IDs,
    # retaining the existing owner/document identity fence and 500-ID batch cap.
    ids = list(dict.fromkeys(memory_ids))
    items: List[MemoryItem] = []
    for offset in range(0, len(ids), MAX_PRODUCT_MEMORY_READ_LIMIT):
        items.extend(
            fetch_authoritative_product_memory_items_by_ids(
                uid, ids[offset : offset + MAX_PRODUCT_MEMORY_READ_LIMIT], db_client=db_client
            )
        )
    return items


def _can_cite(item: MemoryItem) -> bool:
    return (
        is_indexable_long_term_atom(item)
        and is_default_access_eligible(item, MemoryAccessPolicy.for_omi_chat()).allowed
        and item.valid_to is None
        and not (item.promotion or {}).get("is_locked")
        and not (channel_private_filter_active() and is_channel_private_memory(item))
    )


def _long_term_memory_ids(uid: str, memory_ids: Iterable[str], *, db_client: Any) -> Set[str]:
    items = _graph_memory_items(uid, memory_ids, db_client=db_client)
    return {item.memory_id for item in items if _can_cite(item)}


def _normalize_hops(requested: int) -> Tuple[int, bool]:
    if requested < 1:
        return 1, True
    if requested > MAX_TRAVERSAL_HOPS:
        return MAX_TRAVERSAL_HOPS, True
    return requested, False


def _resolve_seed_node_ids(nodes: List[GraphNode], entity_query: str) -> List[str]:
    query = (entity_query or "").strip().lower()
    if not query:
        return []

    exact: List[str] = []
    partial: List[str] = []
    for node in nodes:
        node_id = node.get("id")
        if not node_id:
            continue
        label = (node.get("label") or "").lower()
        raw_aliases = node.get("aliases")
        aliases = (
            [str(alias).lower() for alias in cast(List[Any], raw_aliases)] if isinstance(raw_aliases, list) else []
        )
        if label == query or query in aliases:
            exact.append(node_id)
        elif query in label or any(query in alias for alias in aliases):
            partial.append(node_id)

    return exact or partial


def _build_adjacency(edges: List[GraphEdge]) -> Dict[str, List[GraphEdge]]:
    adjacency: Dict[str, List[GraphEdge]] = {}
    for edge in edges:
        source_id = edge.get("source_id")
        target_id = edge.get("target_id")
        if not source_id or not target_id:
            continue
        adjacency.setdefault(source_id, []).append(edge)
        reverse: GraphEdge = {
            "id": edge.get("id"),
            "source_id": target_id,
            "target_id": source_id,
            "label": edge.get("label", ""),
            "memory_ids": edge.get("memory_ids") or [],
            "_reversed": True,
        }
        adjacency.setdefault(target_id, []).append(reverse)
    return adjacency


def _edge_triple(
    edge: GraphEdge,
    nodes_by_id: Dict[str, GraphNode],
    hop_distance: int,
    allowed_memory_ids: Set[str],
) -> Optional[GraphTriple]:
    raw_memory_ids = edge.get("memory_ids")
    memory_ids = (
        tuple(
            memory_id
            for memory_id in cast(List[Any], raw_memory_ids)
            if isinstance(memory_id, str) and memory_id in allowed_memory_ids
        )
        if isinstance(raw_memory_ids, list)
        else ()
    )
    if not memory_ids:
        return None

    source = nodes_by_id.get(edge.get("source_id") or "")
    target = nodes_by_id.get(edge.get("target_id") or "")
    if not source or not target:
        return None

    return GraphTriple(
        source_id=source["id"],
        source_label=source.get("label", ""),
        relation=edge.get("label", ""),
        target_id=target["id"],
        target_label=target.get("label", ""),
        memory_ids=memory_ids,
        hop_distance=hop_distance,
    )


def traverse_knowledge_graph(
    uid: str,
    entity_query: str,
    *,
    hops: int = 1,
    db_client: Any = None,
    graph: Optional[Dict[str, Any]] = None,
) -> TraversalResult:
    """Read-only BFS neighborhood expansion capped at ``MAX_TRAVERSAL_HOPS``."""
    client = db_client if db_client is not None else default_db_client
    effective_hops, hops_capped = _normalize_hops(hops)
    result = TraversalResult(
        entity_query=entity_query,
        requested_hops=hops,
        effective_hops=effective_hops,
        hops_capped=hops_capped,
    )

    if not user_allows_kg_traversal(uid, db_client=client):
        result.skipped_reason = "invalid_uid"
        return result

    supplied = graph is not None
    sources: kg_db.AssertionSources = {}
    if graph is None:
        graph = kg_db.get_knowledge_graph(uid, db_client=client, assertion_sources=sources)

    raw_nodes = graph.get("nodes")
    raw_edges = graph.get("edges")
    nodes = cast(List[GraphNode], raw_nodes) if isinstance(raw_nodes, list) else []
    edges = cast(List[GraphEdge], raw_edges) if isinstance(raw_edges, list) else []
    result.seed_node_ids = _resolve_seed_node_ids(nodes, entity_query)
    serve_current = os.getenv("KG_CHAT_LABELS_MODE", "count") == "current"
    flag_evaluations.record("KG_CHAT_LABELS_MODE", not serve_current)
    if serve_current and not result.seed_node_ids:
        # Count mode never expands the original lookup on a miss.
        result.seed_node_ids = kg_chat_labels.current_seeds(sources, entity_query)

    # Only edge references can contribute to a triple; unrelated corpus rows
    # cannot affect traversal. Do not truncate references: batch all of them.
    referenced_ids = (
        memory_id
        for edge in edges
        if isinstance((raw_ids := edge.get("memory_ids")), list)
        for memory_id in cast(List[Any], raw_ids)
        if isinstance(memory_id, str)
    )
    allowed_memory_ids = _long_term_memory_ids(uid, referenced_ids, db_client=client) if result.seed_node_ids else set()
    # Select citations before spending the source budget. Firestore returns
    # them unordered, so restore traversal order before picking the first 100.
    triples = _walk(result, nodes, edges, allowed_memory_ids)
    cited = list(dict.fromkeys(mid for triple in triples for mid in triple.memory_ids))
    latest = {item.memory_id: item for item in _graph_memory_items(uid, cited, db_client=client) if _can_cite(item)}
    ordered = [latest[mid] for mid in cited if mid in latest]
    visible = visible_citations(uid, ordered, client=client)
    if visible is None:
        result.seed_node_ids = []
        result.skipped_reason = "access_unavailable"
        return result

    # Re-walk only checked sources. Removing a bridge must also disconnect
    # second-hop facts. No additional documents are read for this walk.
    result.triples = triples if len(visible) == len(cited) else _walk(result, nodes, edges, set(visible))
    _attach_citations(result, nodes, visible)
    if supplied:
        return result

    try:
        candidate, kept = _current_names(result, sources, visible)
        if not serve_current:
            kg_chat_labels.observe(len(result.triples), len(candidate.triples), kept, bool(candidate.seed_node_ids))
    except Exception:
        kg_chat_labels.observe_error()
        if serve_current:
            return TraversalResult(entity_query, hops, effective_hops, hops_capped, skipped_reason="access_unavailable")
        return result
    return candidate if serve_current else result


def _attach_citations(result: TraversalResult, nodes: List[GraphNode], visible: Dict[str, MemoryItem]) -> None:
    if not result.triples:
        result.seed_node_ids = []
    used = {node for t in result.triples for node in (t.source_id, t.target_id)}
    result.nodes = sorted((node for node in nodes if node.get("id") in used), key=lambda node: node["id"])
    for mid in dict.fromkeys(mid for t in result.triples for mid in t.memory_ids):
        result.memory_citations.append({"memory_id": mid, "content": (visible[mid].content or "").strip()})


def _current_names(
    original: TraversalResult, sources: kg_db.AssertionSources, visible: Dict[str, MemoryItem]
) -> Tuple[TraversalResult, Tuple[int, int, int]]:
    # Reuse the exact relationships and checked items behind this answer.
    # Follow only paths reachable from a name confirmed on an original endpoint.
    links = [(t.source_id, t.target_id, t.relation, t.memory_ids) for t in original.triples]
    nodes, edges, supported, named, origins = kg_chat_labels.current_graph(links, sources, visible)
    candidate = replace(
        original,
        seed_node_ids=_resolve_seed_node_ids(nodes, original.entity_query),
        nodes=[],
        triples=[],
        memory_citations=[],
    )
    candidate.triples = _walk(candidate, nodes, edges, set(visible))
    _attach_citations(candidate, nodes, visible)
    retained = {
        index
        for triple in candidate.triples
        for mid in triple.memory_ids
        for index in origins[(frozenset((triple.source_id, triple.target_id)), triple.relation, mid)]
    }
    return candidate, (len(supported), len(named), len(retained))


def _walk(
    result: TraversalResult, nodes: List[GraphNode], edges: List[GraphEdge], allowed_memory_ids: Set[str]
) -> List[GraphTriple]:
    if not result.seed_node_ids or not allowed_memory_ids:
        return []
    effective_hops = result.effective_hops
    nodes_by_id: Dict[str, GraphNode] = {
        node_id: node for node in nodes if isinstance((node_id := node.get("id")), str)
    }
    adjacency = _build_adjacency(edges)
    visited_nodes: Set[str] = set()
    collected_edge_ids: Set[str] = set()
    collected_triples: List[GraphTriple] = []

    frontier: List[Tuple[str, int]] = [(node_id, 0) for node_id in result.seed_node_ids]
    for node_id in result.seed_node_ids:
        visited_nodes.add(node_id)

    while frontier and len(collected_triples) < MAX_TRIPLES:
        current_id, depth = frontier.pop(0)
        if depth >= effective_hops:
            continue

        node_edges = adjacency.get(current_id, [])[:MAX_EDGES_PER_NODE]
        for edge in node_edges:
            edge_id = edge.get("id")
            if edge_id and edge_id in collected_edge_ids:
                continue

            triple = _edge_triple(edge, nodes_by_id, depth + 1, allowed_memory_ids)
            if triple is None:
                continue

            if edge_id:
                collected_edge_ids.add(edge_id)
            collected_triples.append(triple)
            if len(collected_triples) >= MAX_TRIPLES:
                break

            neighbor_id = edge.get("target_id")
            if neighbor_id:
                if neighbor_id not in visited_nodes and depth + 1 < effective_hops:
                    visited_nodes.add(neighbor_id)
                    frontier.append((neighbor_id, depth + 1))

    return collected_triples


def format_traversal_result(result: TraversalResult) -> str:
    if result.skipped_reason in {"invalid_uid", "access_unavailable"}:
        return "Knowledge graph traversal is unavailable for this account."

    if not result.seed_node_ids:
        return f"No knowledge-graph entities matched '{result.entity_query}'."

    lines = [
        f"Knowledge graph neighborhood for '{result.entity_query}' "
        f"({result.effective_hops} hop{'s' if result.effective_hops != 1 else ''}"
        f"{', hop budget capped' if result.hops_capped else ''}):",
        "",
    ]

    if not result.triples:
        lines.append("No connected long-term relationships found within the hop budget.")
        return "\n".join(lines)

    for triple in result.triples:
        lines.append(
            f"- {triple.source_label} --{triple.relation}--> {triple.target_label} "
            f"(hop {triple.hop_distance}, memories: {', '.join(triple.memory_ids)})"
        )

    if result.memory_citations:
        lines.append("")
        lines.append("Cited long-term atoms:")
        for citation in result.memory_citations:
            lines.append(f"- [{citation['memory_id']}] {citation['content']}")

    if len(result.triples) >= MAX_TRIPLES:
        lines.append("")
        lines.append(f"(Subgraph capped at {MAX_TRIPLES} triples.)")

    return "\n".join(lines)
