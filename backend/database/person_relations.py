"""Owner-scoped relation links between people.

``users/{uid}/person_relations/{link_id}`` holds one link per ordered pair
(a, b), so a new label for the same pair replaces the old one. A link the
owner set, confirmed or rejected is ``decided_by_user``: automation may add
sources to it and nothing else. ``person_relation_rejections`` keeps every
"no" as (a, b, kind, words), so the same proposal is never offered again, even
after the owner sets a different link for that pair.

Endpoints keep the entity ids they were written with, so after a merge one
pair can be spread over several ids. Every decision therefore takes the pair's
existing links and candidate rejection ids across all identities of both
people (``utils.relations`` resolves them through the merge redirect). Owner
writes land on the canonical ids and retire the older rows of the pair.
A link's ``guess`` and the Review journal are encrypted like other Review content.
"""

import hashlib
import json
import logging
from datetime import datetime, timezone
from itertools import product
from typing import Any, Iterable

from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from database import review_queries, review_store as store
from database.read_boundary import parse_payload_strict
from models.relations import normalized_relation_words
from models.review import ReviewChange

logger = logging.getLogger(__name__)

MAX_LINKS_PER_SIDE = 100
VISIBLE_LINK_STATES = ('confirmed', 'proposed')
# Caps get_all fan-out at MAX_IDENTITIES**2 (100 docs) per pair; heavily merged
# people beyond this cap are logged so truncation is never silent.
MAX_IDENTITIES = 10
# The fields a Review answer owns; sources may grow underneath it.
_OWNED = ('a', 'b', 'relation', 'kind', 'state', 'decided_by_user')


def _client(firestore_client: Any = None) -> Any:
    # One client with the Review store, so a link and its journal row always
    # commit through the same transaction.
    return firestore_client if firestore_client is not None else store.client()


def _links(uid: str, client: Any) -> Any:
    return client.collection('users').document(uid).collection('person_relations')


def _rejections(uid: str, client: Any) -> Any:
    return client.collection('users').document(uid).collection('person_relation_rejections')


def _hash(parts: list[str]) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode('utf-8')).hexdigest()


def link_id(a: str, b: str) -> str:
    return _hash([a, b])


def rejection_id(a: str, b: str, kind: str, relation: str) -> str:
    return _hash([a, b, kind, normalized_relation_words(relation)])


def bound_identities(ids: Iterable[str], *, context: str) -> list[str]:
    """Deduplicate and cap merged identities, logging when older merged ids are truncated."""
    unique = list(dict.fromkeys(ids))
    if len(unique) > MAX_IDENTITIES:
        logger.warning(
            'person_relations.%s: truncating %d merged identities to MAX_IDENTITIES=%d; '
            'older merged links or rejections outside the cap may be missed',
            context,
            len(unique),
            MAX_IDENTITIES,
        )
        return unique[:MAX_IDENTITIES]
    return unique


def rejection_ids(a_ids: Iterable[str], b_ids: Iterable[str], kind: str, relation: str) -> list[str]:
    """Every id a rejection of these words for this pair may be stored under."""
    a_ids = bound_identities(a_ids, context='rejection_ids')
    b_ids = bound_identities(b_ids, context='rejection_ids')
    return list(dict.fromkeys(rejection_id(a, b, kind, relation) for a, b in product(a_ids, b_ids)))


def precedence(row: dict) -> tuple:
    """Which of a pair's links speaks for it: the owner's latest word, else the latest guess."""
    return (bool(row.get('decided_by_user')), row['updated_at'])


def _same_words(row: dict, kind: str, relation: str) -> bool:
    words = normalized_relation_words(row.get('relation') or '')
    return row.get('kind') == kind and words == normalized_relation_words(relation)


def _with_source(sources: list | None, source_id: str | None) -> list[str]:
    merged = list(sources or [])
    if source_id and source_id not in merged:
        merged.append(source_id)
    return merged


def _union_sources(rows: Iterable[dict | None]) -> list[str]:
    merged: list[str] = []
    for row in rows:
        for source in (row or {}).get('sources') or []:
            merged = _with_source(merged, source)
    return merged


def _rejection(a: str, b: str, kind: str, relation: str, now: datetime) -> dict:
    return {'a': a, 'b': b, 'kind': kind, 'relation': normalized_relation_words(relation), 'at': now}


def _read(uid: str, tx: Any, ref: Any) -> dict | None:
    return store.decode_doc(uid, ref.get(transaction=tx).to_dict())


def _write(uid: str, tx: Any, ref: Any, row: dict) -> None:
    tx.set(ref, store.encode_doc(uid, row))


def links_touching(uid: str, entity_ids: list[str], *, firestore_client: Any = None) -> list[dict]:
    """Visible (confirmed/proposed) links whose a or b is one of these ids, newest first, bounded per side and state."""
    ids = sorted(set(entity_ids))[:30]
    if not ids:
        return []
    collection = _links(uid, _client(firestore_client))
    rows: dict[str, dict] = {}
    for state in VISIBLE_LINK_STATES:
        for spec in (review_queries.RELATION_LINKS_BY_A, review_queries.RELATION_LINKS_BY_B):
            query = spec.build(collection, {'state': state, 'entity_ids': ids}, field_filter_factory=FieldFilter)
            for snapshot in query.order_by('updated_at', direction='DESCENDING').limit(MAX_LINKS_PER_SIDE).stream():
                data = store.decode_doc(uid, snapshot.to_dict()) or {}
                if data.get('a') and data.get('b') and data.get('relation') and data.get('updated_at'):
                    rows[snapshot.id] = {**data, 'link_id': snapshot.id}
    return sorted(rows.values(), key=lambda row: (row['updated_at'], row['link_id']), reverse=True)


def pair_links(
    uid: str, a_ids: Iterable[str], b_ids: Iterable[str], *, firestore_client: Any = None
) -> list[dict]:
    """Every stored link of this ordered pair under any of its ids, read exactly by id.

    Link ids are deterministic over (a, b), so no listing is needed and no
    older row of the pair can fall outside a page.
    """
    a_ids = bound_identities(a_ids, context='pair_links')
    b_ids = bound_identities(b_ids, context='pair_links')
    client = _client(firestore_client)
    keys = list(dict.fromkeys(link_id(a, b) for a, b in product(a_ids, b_ids)))
    rows = []
    for snapshot in client.get_all([_links(uid, client).document(key) for key in keys]):
        data = store.decode_doc(uid, snapshot.to_dict()) if snapshot.exists else None
        if data and data.get('a') and data.get('updated_at'):
            rows.append({**data, 'link_id': snapshot.id})
    return rows


def get_link(uid: str, link_id: str, *, firestore_client: Any = None) -> dict | None:
    data = store.decode_doc(uid, _links(uid, _client(firestore_client)).document(link_id).get().to_dict())
    return {**data, 'link_id': link_id} if data else None


def proposal_gate(uid: str, pair_rows: list[dict], candidate_rejections: list[str]) -> str | None:
    """Why a proposal for this pair must not be asked (``decided`` / ``rejected``), else None."""
    if any(row.get('decided_by_user') for row in pair_rows):
        return 'decided'
    client = store.client()
    refs = [_rejections(uid, client).document(key) for key in candidate_rejections]
    if refs and any(snapshot.exists for snapshot in client.get_all(refs)):
        return 'rejected'
    return None


def _retired(uid: str, client: Any, ref: Any, superseded: Iterable[str]) -> list[Any]:
    return [_links(uid, client).document(key) for key in dict.fromkeys(superseded) if key != ref.id]


def set_user_link(
    uid: str,
    *,
    a: str,
    b: str,
    relation: str,
    kind: str,
    superseded: Iterable[str] = (),
    now: datetime | None = None,
) -> dict:
    """The owner's own link for this pair, replacing its label and any older rows of the pair."""
    return _owner_decision(
        uid, a=a, b=b, relation=relation, kind=kind, state='confirmed', superseded=superseded, now=now
    )


def reject_user_pair(
    uid: str,
    *,
    a: str,
    b: str,
    relation: str,
    kind: str,
    superseded: Iterable[str] = (),
    now: datetime | None = None,
) -> dict:
    """Owner removal: the pair's link turns rejected, its words join the rejections, older rows go."""
    return _owner_decision(
        uid, a=a, b=b, relation=relation, kind=kind, state='rejected', superseded=superseded, now=now
    )


def _owner_decision(
    uid: str,
    *,
    a: str,
    b: str,
    relation: str,
    kind: str,
    state: str,
    superseded: Iterable[str],
    now: datetime | None,
) -> dict:
    now = now or datetime.now(timezone.utc)
    client = store.client()
    ref = _links(uid, client).document(link_id(a, b))
    older = _retired(uid, client, ref, superseded)
    rejection = _rejections(uid, client).document(rejection_id(a, b, kind, relation))

    @firestore.transactional
    def apply(tx):
        current = _read(uid, tx, ref)
        previous = [_read(uid, tx, other) for other in older]
        if state == 'rejected' and not rejection.get(transaction=tx).exists:
            tx.set(rejection, store.encode_doc(uid, _rejection(a, b, kind, relation, now)))
        row = {
            'a': a,
            'b': b,
            'relation': relation,
            'kind': kind,
            'state': state,
            'decided_by_user': True,
            'guess': None,
            'sources': _union_sources([current, *previous]),
            'updated_at': now,
        }
        _write(uid, tx, ref, row)
        for other, data in zip(older, previous):
            if data is not None:
                tx.delete(other)
        return row

    return {**apply(client.transaction()), 'link_id': ref.id}


def propose_link(
    uid: str,
    *,
    a: str,
    b: str,
    relation: str,
    kind: str,
    guess: str,
    source_id: str | None,
    pair_ids: Iterable[str],
    candidate_rejections: list[str],
    now: datetime | None = None,
) -> str:
    """Automatic writer, called only once the proposal's card is queued.

    Returns ``proposed``, or why not (``rejected`` / ``decided``). A decided link
    keeps everything but may gain the source when the proposal agrees with it.
    """
    store.require_enabled(uid)
    now = now or datetime.now(timezone.utc)
    client = store.client()
    ref = _links(uid, client).document(link_id(a, b))
    others = _retired(uid, client, ref, pair_ids)
    rejections = [_rejections(uid, client).document(key) for key in candidate_rejections]

    @firestore.transactional
    def apply(tx):
        store.validate_records(uid, tx, None)
        current = _read(uid, tx, ref)
        rows = [(ref, current), *((other, _read(uid, tx, other)) for other in others)]
        if any(rejection.get(transaction=tx).exists for rejection in rejections):
            return 'rejected'
        decided = [(target, row) for target, row in rows if row and row.get('decided_by_user')]
        if decided:
            target, row = max(decided, key=lambda pair: precedence(pair[1]))
            agrees = row.get('state') == 'confirmed' and _same_words(row, kind, relation)
            if agrees and source_id and source_id not in (row.get('sources') or []):
                _write(uid, tx, target, {**row, 'sources': _with_source(row.get('sources'), source_id)})
            return 'decided'
        _write(
            uid,
            tx,
            ref,
            {
                'a': a,
                'b': b,
                'relation': relation,
                'kind': kind,
                'state': 'proposed',
                'decided_by_user': False,
                'guess': guess,
                'sources': _with_source((current or {}).get('sources'), source_id),
                'updated_at': now,
            },
        )
        return 'proposed'

    return apply(client.transaction())


def record_review_yes(
    uid: str,
    change: ReviewChange,
    *,
    a: str,
    b: str,
    relation: str,
    kind: str,
    source_id: str | None,
    edit_key: str,
    pair_ids: Iterable[str],
    candidate_rejections: list[str],
) -> ReviewChange | None:
    """Confirm a proposal and journal the exact before/after link for Undo, in one transaction.

    Returns None when the owner's link already says this. A rejected proposal,
    or a pair the owner already decided differently, is stale.
    """
    store.require_enabled(uid)
    client = store.client()
    ref = _links(uid, client).document(link_id(a, b))
    others = _retired(uid, client, ref, pair_ids)
    rejections = [_rejections(uid, client).document(key) for key in candidate_rejections]
    journal = store.user(uid).collection('review_changes').document(store.safe_id(change.change_id))

    @firestore.transactional
    def apply(tx):
        store.validate_records(uid, tx, None)
        prior = store.decode_doc(uid, journal.get(transaction=tx).to_dict())
        current = _read(uid, tx, ref)
        rows = [row for row in [current, *(_read(uid, tx, other) for other in others)] if row]
        rejected = any(rejection.get(transaction=tx).exists for rejection in rejections)
        if prior:
            if prior.get('edit_key') != edit_key:
                raise store.ReviewConflict('Change identity conflict')
            return parse_payload_strict(ReviewChange, prior['change'], document_path='review_changes')
        if rejected:
            raise store.ReviewStale('The owner rejected this relation')
        decided = [row for row in rows if row.get('decided_by_user')]
        if decided:
            latest = max(decided, key=precedence)
            if latest.get('state') == 'confirmed' and _same_words(latest, kind, relation):
                return None
            raise store.ReviewStale('The owner already decided this relation')
        after = {
            'a': a,
            'b': b,
            'relation': relation,
            'kind': kind,
            'state': 'confirmed',
            'decided_by_user': True,
            'guess': (current or {}).get('guess'),
            'sources': _with_source(_union_sources([current, *rows]), source_id),
            'updated_at': change.created_at,
        }
        _write(uid, tx, ref, after)
        tx.set(
            journal,
            store.encode_doc(
                uid,
                {
                    'change': change.model_dump(mode='python'),
                    'created_at': change.created_at,
                    'edit_key': edit_key,
                    'person_relation': {'link_id': ref.id, 'before': current, 'after': after},
                },
            ),
        )
        return change

    return apply(client.transaction())


def record_review_no(
    uid: str,
    *,
    a: str,
    b: str,
    relation: str,
    kind: str,
    pair_ids: Iterable[str],
    now: datetime | None = None,
) -> None:
    """Record the rejection; the proposed link it answers becomes the owner's rejected link."""
    now = now or datetime.now(timezone.utc)
    client = store.client()
    ref = _links(uid, client).document(link_id(a, b))
    others = _retired(uid, client, ref, pair_ids)
    rejection = _rejections(uid, client).document(rejection_id(a, b, kind, relation))

    @firestore.transactional
    def apply(tx):
        current = _read(uid, tx, ref)
        rows = [current, *(_read(uid, tx, other) for other in others)]
        rejected = rejection.get(transaction=tx).exists
        if not rejected:
            tx.set(rejection, store.encode_doc(uid, _rejection(a, b, kind, relation, now)))
        if any((row or {}).get('decided_by_user') for row in rows) or (
            current and not _same_words(current, kind, relation)
        ):
            # The owner's own link, or a newer guess with other words, is not what was answered.
            return
        _write(
            uid,
            tx,
            ref,
            {
                'a': a,
                'b': b,
                'relation': relation,
                'kind': kind,
                'state': 'rejected',
                'decided_by_user': True,
                'guess': (current or {}).get('guess'),
                'sources': list((current or {}).get('sources') or []),
                'updated_at': now,
            },
        )

    apply(client.transaction())


def _matches(row: dict | None, expected: dict | None) -> bool:
    if row is None or expected is None:
        return row is None and expected is None
    return all(row.get(key) == expected.get(key) for key in _OWNED)


def set_review_link_undone(uid: str, change_id: str, undone: bool, *, now: datetime | None = None) -> ReviewChange:
    """Undo puts the link back exactly as the yes found it; Redo confirms it again.

    Either direction refuses when the owner has changed the link since.
    """
    now = now or datetime.now(timezone.utc)
    journal = store.user(uid).collection('review_changes').document(store.safe_id(change_id))

    @firestore.transactional
    def apply(tx):
        data = store.decode_doc(uid, journal.get(transaction=tx).to_dict())
        if not data or not data.get('person_relation'):
            raise store.ReviewNotFound('Change not found')
        if data['change']['undone'] == undone:
            return parse_payload_strict(ReviewChange, data['change'], document_path='review_changes')
        entry = data['person_relation']
        ref = _links(uid, store.client()).document(entry['link_id'])
        current = _read(uid, tx, ref)
        expected, destination = (entry['after'], entry['before']) if undone else (entry['before'], entry['after'])
        if not _matches(current, expected):
            raise store.ReviewConflict('Relation has a newer edit')
        if destination is None:
            tx.delete(ref)
        else:
            # Keep the evidence of both states: Redo after an Undo that deleted
            # the row must not drop the confirmed link's own sources.
            sources = _union_sources([destination, current])
            _write(uid, tx, ref, {**destination, 'sources': sources, 'updated_at': now})
        if undone:
            marker = store.user(uid).collection('review_do_not_redo').document(store.safe_id(data['edit_key']))
            tx.set(marker, {'edit_key': data['edit_key'], 'change_id': change_id, 'created_at': now})
        data['change'] = {**data['change'], 'undone': undone}
        tx.set(journal, store.encode_doc(uid, data))
        return parse_payload_strict(ReviewChange, data['change'], document_path='review_changes')

    return apply(store.client().transaction())
