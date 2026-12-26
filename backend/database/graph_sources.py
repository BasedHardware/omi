"""Request-local source checks for the app graph."""

from typing import Any

from database.conversation_markers import deleted_ids, has_markers
from database.conversation_sources import linked_conversation_ids


class GraphSources:
    def __init__(self, uid: str, client: Any):
        self._uid = uid
        self._client = client
        self._present: bool | None = None
        self._checked: set[str] = set()
        self._deleted: set[str] = set()

    def present(self) -> bool:
        if self._present is None:
            self._present = has_markers(self._uid, client=self._client)
        return self._present

    def visible(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        links = [linked_conversation_ids(row) for row in rows]
        pending = {cid for refs in links for cid in refs} - self._checked
        if pending and self.present():
            self._deleted.update(deleted_ids(self._uid, pending, client=self._client, batch_get=True))
            self._checked.update(pending)
        return [row for row, refs in zip(rows, links) if refs.isdisjoint(self._deleted)]


def keep_named_and_bridges(
    nodes: list[dict[str, Any]], edges: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Evaluate only edges actually returned on this page. The app coalesces owner aliases."""
    owners = {n['id'] for n in nodes if n['id'] in ('user', 'user-node') or n.get('node_type') == 'user'}
    named = owners | {n['id'] for n in nodes if str(n.get('label') or '').strip()}
    neighbors: dict[str, set[str]] = {}
    for edge in edges:
        left, right = edge['source_id'], edge['target_id']
        for node, other in ((left, right), (right, left)):
            if node not in named and other in named:
                neighbors.setdefault(node, set()).add('user' if other in owners else other)
    keep = named | {node for node, adjacent in neighbors.items() if len(adjacent) >= 2}
    return (
        [node for node in nodes if node['id'] in keep],
        [edge for edge in edges if edge['source_id'] in keep and edge['target_id'] in keep],
    )
