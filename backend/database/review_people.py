"""Keep a Review undo tied to the two people even after a rename or another merge."""

import json
from itertools import product

from database import review_store as store
from models.agent_refs import base_ref

_MAX_DREAM_PAIRS = 16
# Lookups include missing markers. Only existing markers cost a write on
# merge and Undo. Leave room for the ledger, journal and direct pair.
_MAX_OWNER_READS = 10_000
_MAX_LIFTED_MARKERS = 350
_GROUP_LIMIT = 'These groups are too large to merge at once. Undo a recent merge before trying again.'


class UnverifiedPair(store.ReviewConflict):
    pass


def _person(value):
    return isinstance(value, str) and value.startswith('person:') and len(value) > len('person:') and '/' not in value


def pair_for(edit, records):
    if getattr(edit, 'kind', None) != 'merge_people':
        return None
    # Old offers can lack a source snapshot. Never infer identity from labels.
    pair = []
    for ref in (edit.target, edit.other):
        row = records.get(base_ref(ref)) if ref and isinstance(records, dict) else None
        pair.append(row.get('entity_id') if isinstance(row, dict) else None)
    return tuple(pair)


def _refs(entity):
    return ('entity/' + entity, 'people/' + entity.removeprefix('person:'), 'knowledge_nodes/' + entity)


def keys(pair):
    """Canonical key first, then existing Dream and same-person Review spellings."""
    if not isinstance(pair, (list, tuple)) or len(pair) != 2 or not all(map(_person, pair)) or pair[0] == pair[1]:
        return ()
    left, right = sorted(pair)
    result = []
    for refs in product(_refs(left), _refs(right)):
        # Match tools.edit_key exactly, including the default JSON separators.
        digest = store.safe_id(json.dumps(sorted(refs)))
        result.extend(('agent:merge_people:' + digest, 'dream:merge_people:' + digest))
    return (*result, f'merge:{left}:{right}')


def _groups(uid, pair, tx, roots, *, explicit):
    """Walk only the two current redirect trees. A child retains its own children."""
    keys_per_pair = len(keys(pair))
    groups = [{pair[0]}, {pair[1]}]
    frontier = {root: (side, None) for side, root in enumerate(pair)}
    nodes = store.user(uid).collection('knowledge_nodes')
    while frontier:
        if roots is None or not frontier.keys() <= roots.keys():
            refs = [nodes.document(key) for key in frontier]
            roots = {}
            for start in range(0, len(refs), 100):
                rows = store.client().get_all(
                    refs[start : start + 100], transaction=tx, field_paths=['merged_entity_ids', 'redirect_entity_id']
                )
                roots.update((snap.id, snap.to_dict() or {}) for snap in rows)
        # Report redirected roots before inspecting the other root's children,
        # independent of the order in which Firestore returns the documents.
        if any(
            parent is None and roots.get(key, {}).get('redirect_entity_id') for key, (_, parent) in frontier.items()
        ):
            raise UnverifiedPair('agent_person_already_merged')
        children = {}
        for key, (side, parent) in frontier.items():
            row = roots.get(key, {})
            if parent and row.get('redirect_entity_id') != parent:
                raise UnverifiedPair('Person redirect changed')
            members = row.get('merged_entity_ids', [])
            if not isinstance(members, list):
                raise UnverifiedPair('Invalid merged people')
            for member in members:
                if not _person(member) or member in groups[0] or member in groups[1]:
                    raise UnverifiedPair('Invalid merged person')
                groups[side].add(member)
                pairs = len(groups[0]) * len(groups[1])
                if explicit:
                    if pairs * keys_per_pair + len(groups[0]) + len(groups[1]) > _MAX_OWNER_READS:
                        raise UnverifiedPair(_GROUP_LIMIT)
                elif pairs > _MAX_DREAM_PAIRS:
                    raise UnverifiedPair('Too many people to verify in one merge')
                children[member] = (side, key)
        frontier = children
        roots = None
    return groups


def markers(uid, pair, *, tx=None, roots=None, explicit=False):
    if not keys(pair):
        return {}
    collection = store.user(uid).collection('review_do_not_redo')
    left, right = _groups(uid, pair, tx, roots, explicit=explicit)
    # Use the keys we derived, never fields supplied by a marker, for an eventual Undo.
    requested = {store.safe_id(key): key for link in product(left, right) for key in keys(link)}
    refs = [collection.document(doc_id) for doc_id in requested]
    result = {}
    for start in range(0, len(refs), 100):
        rows = store.client().get_all(refs[start : start + 100], transaction=tx)
        result.update((requested[row.id], row) for row in rows if row.exists)
        if len(result) > _MAX_LIFTED_MARKERS:
            raise UnverifiedPair(_GROUP_LIMIT)
    return result
