"""Social tree writes: the owner's own links and answers to Review proposals.

What the owner sets, confirms or rejects is final. Automatic proposals only
fill gaps: a pair the owner decided is never proposed again (it may only gain
sources), and every "no" is kept so the same words are never asked twice.
A pair is always judged across every id its two people have had, so a merge
cannot bring back a decision made under an older id.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
import logging
from uuid import uuid4

from database import people as people_db, person_relations, review_store as store, users as users_db
from database.entities import person_entity_id
from models.agent_refs import base_ref
from models.relations import RelationCreate, RelationResponse
from models.review import ChangeRef, EntitySummary, RelationItem, ReviewChange
from utils import entity_pages

logger = logging.getLogger(__name__)

# Cap active people when POST /v1/relations creates a brand-new placeholder so
# fail_open write rate limits cannot flood users/{uid}/people with placeholders.
MAX_PLACEHOLDERS = 200


@dataclass(frozen=True)
class Pair:
    a: dict
    b: dict
    rows: list[dict]

    @property
    def row_ids(self) -> list[str]:
        return [row['link_id'] for row in self.rows]

    def rejections(self, kind: str, relation: str) -> list[str]:
        return person_relations.rejection_ids(self.a['identities'], self.b['identities'], kind, relation)


def resolve_pair(uid: str, a_id: str, b_id: str) -> Pair:
    """Both people as they are now, with every stored link of this ordered pair under any of their ids."""
    a = entity_pages.relation_endpoint(uid, a_id)
    b = entity_pages.relation_endpoint(uid, b_id)
    if a['entity_id'] == b['entity_id']:
        raise store.ReviewConflict('A relation needs two different people')
    return Pair(a=a, b=b, rows=person_relations.pair_links(uid, a['identities'], b['identities']))


def suggestion_key(a: str, b: str, kind: str, relation: str) -> str:
    return 'relation:' + person_relations.rejection_id(a, b, kind, relation)


def _placeholder_or_person(uid: str, name: str, *, created_placeholders: list[str] | None = None) -> str:
    """The person with this name, else a placeholder people doc for them.

    A placeholder is an ordinary person row, so rename, speaker labelling and
    same-person merge all keep working on it. Reusing an existing person by
    name never counts against MAX_PLACEHOLDERS.
    """
    existing = users_db.get_person_by_name(uid, name)
    if existing is not None:
        return person_entity_id(existing['id'])
    if users_db.count_people(uid) >= MAX_PLACEHOLDERS:
        raise store.ReviewConflict('Placeholder person limit reached')
    now = datetime.now(timezone.utc)
    new_id = str(uuid4())
    person = people_db.get_or_create_person_by_name(
        uid, {'id': new_id, 'name': name, 'created_at': now, 'updated_at': now, 'is_placeholder': True}
    )
    if created_placeholders is not None and person.id == new_id:
        created_placeholders.append(new_id)
    return person_entity_id(person.id)


def _cleanup_orphan_placeholders(uid: str, placeholder_ids: list[str]) -> None:
    for person_id in placeholder_ids:
        try:
            users_db.delete_person(uid, person_id)
        except Exception:
            logger.warning('relations.create_link: failed to clean up orphan placeholder %s', person_id, exc_info=True)


def _response(row: dict, a: dict, b: dict) -> RelationResponse:
    return RelationResponse(
        link_id=row['link_id'],
        a=entity_pages.endpoint_ref(a),
        b=entity_pages.endpoint_ref(b),
        relation=row['relation'],
        kind=row['kind'],
        state=row['state'],
        decided_by_user=row['decided_by_user'],
        guess=row.get('guess'),
        sources=row.get('sources') or [],
        updated_at=row['updated_at'],
    )


def create_link(uid: str, request: RelationCreate) -> RelationResponse:
    if request.a_name is not None and request.a_name.casefold() == (request.b_name or '').casefold():
        raise store.ReviewConflict('A relation needs two different people')
    # Every given id is checked before a placeholder is created for a name.
    if request.a is not None:
        entity_pages.relation_endpoint(uid, request.a)
    if request.b is not None:
        entity_pages.relation_endpoint(uid, request.b)
    created_placeholders: list[str] = []
    try:
        a_id = (
            request.a
            if request.a is not None
            else _placeholder_or_person(uid, request.a_name or '', created_placeholders=created_placeholders)
        )
        b_id = (
            request.b
            if request.b is not None
            else _placeholder_or_person(uid, request.b_name or '', created_placeholders=created_placeholders)
        )
        pair = resolve_pair(uid, a_id, b_id)
        row = person_relations.set_user_link(
            uid,
            a=pair.a['entity_id'],
            b=pair.b['entity_id'],
            relation=request.relation,
            kind=request.kind,
            superseded=pair.row_ids,
        )
    except Exception:
        _cleanup_orphan_placeholders(uid, created_placeholders)
        raise
    return _response(row, pair.a, pair.b)


def remove_link(uid: str, link_id: str) -> None:
    if not link_id or '/' in link_id or len(link_id) > 128:
        raise store.ReviewNotFound('Relation not found')
    row = person_relations.get_link(uid, link_id)
    if row is None:
        raise store.ReviewNotFound('Relation not found')
    try:
        pair = resolve_pair(uid, row['a'], row['b'])
        a, b, superseded = pair.a['entity_id'], pair.b['entity_id'], [*pair.row_ids, link_id]
    except (store.ReviewNotFound, store.ReviewConflict):
        # A dismissed or merged-away person: reject the row under the ids it has.
        a, b, superseded = row['a'], row['b'], [link_id]
    person_relations.reject_user_pair(
        uid, a=a, b=b, relation=row['relation'], kind=row['kind'], superseded=superseded
    )


def evidence_conversation(source_ref: str | None) -> str | None:
    ref = base_ref(source_ref or '')
    return ref.split('/', 1)[1] if ref.startswith('conversations/') else None


@dataclass(frozen=True)
class Proposal:
    item: RelationItem
    key: str
    pair: Pair
    source_id: str | None


def _summary(resolved: dict, proposed: EntitySummary) -> EntitySummary:
    return proposed.model_copy(update={'entity_id': resolved['entity_id'], 'type': 'person', 'name': resolved['name']})


def prepare_proposal(uid: str, item: RelationItem, source_ref: str | None) -> Proposal | None:
    """Resolve a proposal to current people; None when it must not be asked. Writes nothing."""
    try:
        pair = resolve_pair(uid, item.a.entity_id, item.b.entity_id)
    except store.ReviewConflict as exc:
        raise ValueError('dream_invalid_relation') from exc
    if person_relations.proposal_gate(uid, pair.rows, pair.rejections(item.kind, item.relation)) is not None:
        return None
    resolved = item.model_copy(update={'a': _summary(pair.a, item.a), 'b': _summary(pair.b, item.b)})
    key = suggestion_key(pair.a['entity_id'], pair.b['entity_id'], item.kind, item.relation)
    return Proposal(item=resolved, key=key, pair=pair, source_id=evidence_conversation(source_ref))


def record_proposal(uid: str, proposal: Proposal) -> str:
    """Write the proposed link; only for a proposal whose card was queued."""
    item = proposal.item
    return person_relations.propose_link(
        uid,
        a=proposal.pair.a['entity_id'],
        b=proposal.pair.b['entity_id'],
        relation=item.relation,
        kind=item.kind,
        guess=item.guess,
        source_id=proposal.source_id,
        pair_ids=proposal.pair.row_ids,
        candidate_rejections=proposal.pair.rejections(item.kind, item.relation),
    )


def card_withdrawn(uid: str, item: RelationItem) -> bool:
    """A queued card stops showing once the owner rejected its words or decided the pair."""
    try:
        pair = resolve_pair(uid, item.a.entity_id, item.b.entity_id)
    except (store.ReviewNotFound, store.ReviewConflict, store.ReviewStale):
        return True
    return person_relations.proposal_gate(uid, pair.rows, pair.rejections(item.kind, item.relation)) is not None


def decline(uid: str, item: RelationItem) -> None:
    try:
        pair = resolve_pair(uid, item.a.entity_id, item.b.entity_id)
        a, b, row_ids = pair.a['entity_id'], pair.b['entity_id'], pair.row_ids
    except (store.ReviewNotFound, store.ReviewConflict):
        # A "no" is still worth remembering for the ids that were asked about.
        a, b, row_ids = item.a.entity_id, item.b.entity_id, []
    person_relations.record_review_no(uid, a=a, b=b, relation=item.relation, kind=item.kind, pair_ids=row_ids)


def accept(uid: str, item_id: str, item: RelationItem, source: dict) -> bool:
    try:
        pair = resolve_pair(uid, item.a.entity_id, item.b.entity_id)
    except store.ReviewNotFound as exc:
        raise store.ReviewStale('Person no longer exists') from exc
    except store.ReviewConflict as exc:
        raise store.ReviewStale('Both people are now the same person') from exc
    a, b = pair.a, pair.b
    change = ReviewChange(
        change_id=f'review:{store.safe_id(item_id)}',
        kind='other',
        edit_kind='relation',
        title=f"{a['name']} → {b['name']}: {item.relation}",
        reason=item.guess,
        after=item.relation,
        refs=[
            ChangeRef(type='person', id=a['entity_id'], label=a['name']),
            ChangeRef(type='person', id=b['entity_id'], label=b['name']),
        ],
        created_at=datetime.now(timezone.utc),
    )
    result = person_relations.record_review_yes(
        uid,
        change,
        a=a['entity_id'],
        b=b['entity_id'],
        relation=item.relation,
        kind=item.kind,
        source_id=source.get('evidence_conversation_id'),
        edit_key=suggestion_key(a['entity_id'], b['entity_id'], item.kind, item.relation),
        pair_ids=pair.row_ids,
        candidate_rejections=pair.rejections(item.kind, item.relation),
    )
    return result is not None
