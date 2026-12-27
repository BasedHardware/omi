"""Link a Review undo to the same two people across different edit identities."""

import json
from itertools import product

from database import review_store as store
from models.agent_refs import base_ref


def pair_for(edit, records):
    if getattr(edit, 'kind', None) != 'merge_people':
        return None
    # Older offers can lack one of the source snapshots. Never infer identity from labels.
    pair = []
    for ref in (edit.target, edit.other):
        row = records.get(base_ref(ref)) if ref and isinstance(records, dict) else None
        entity = row.get('entity_id') if isinstance(row, dict) else None
        if not isinstance(entity, str) or not entity.startswith('person:'):
            return ()
        pair.append(entity)
    return tuple(pair)


def _refs(entity):
    return ('entity/' + entity, 'people/' + entity.removeprefix('person:'), 'knowledge_nodes/' + entity)


def keys(pair):
    """Existing Dream key spellings and the original same-person Review key."""
    if not pair or len(pair) != 2 or not all(value.startswith('person:') for value in pair):
        return ()
    left, right = sorted(pair)
    result = []
    # Store only the canonical pair key on Undo. Older edits could mix ref formats
    # independently, so look up all known spellings in one bounded batch.
    for refs in product(_refs(left), _refs(right)):
        # Match tools.edit_key exactly, including the default JSON separators.
        digest = store.safe_id(json.dumps(sorted(refs)))
        result.extend(('agent:merge_people:' + digest, 'dream:merge_people:' + digest))
    return (*result, f'merge:{left}:{right}')


def markers(uid, pair_keys, *, tx=None):
    if not pair_keys:
        return []
    collection = store.user(uid).collection('review_do_not_redo')
    refs = [collection.document(store.safe_id(key)) for key in pair_keys]
    return [row for row in store.client().get_all(refs, transaction=tx) if row.exists]
