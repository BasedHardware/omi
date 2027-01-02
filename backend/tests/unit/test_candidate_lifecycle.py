from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

import fakeredis
import pytest
from pydantic import ValidationError

import database.action_items_cache as action_items_cache
import database.action_item_versions as action_item_versions
import database.candidate_integration_outbox as integration_outbox_db
import database.candidates as candidates_db
from database.conversation_effect_fence import ConversationEffectSourceChanged
from models.candidate import CandidateCreate, CandidateStatus
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils.task_intelligence import candidate_service


@pytest.fixture(autouse=True)
def _no_outbound_reminders(monkeypatch):
    """Accepting a Candidate reconciles the task's client reminder; keep that off the wire."""
    import utils.notifications as notifications

    monkeypatch.setattr(notifications, 'send_action_item_update_message', lambda **kwargs: None)
    monkeypatch.setattr(notifications, 'send_action_item_deletion_message', lambda **kwargs: None)


@pytest.fixture
def fake_db(monkeypatch):
    ticket_redis = fakeredis.FakeRedis()
    monkeypatch.setattr(action_item_versions, '_redis', lambda: ticket_redis)
    database = StrictFirestore()
    database.rows[('users', 'user-1', 'task_intelligence_control', 'state')] = {
        'workflow_mode': 'read',
        'account_generation': 3,
    }
    database.rows[('users', 'user-1', 'goals', 'goal-1')] = {
        'id': 'goal-1',
        'goal_id': 'goal-1',
        'title': 'Goal 1',
        'status': 'focused',
        'is_active': True,
        'account_generation': 3,
    }
    database.rows[('users', 'user-1', 'workstreams', 'workstream-1')] = {
        'workstream_id': 'workstream-1',
        'goal_id': 'goal-1',
        'account_generation': 3,
    }

    def transactional(function):
        def run(transaction):
            with transaction.lock:
                return function(transaction)

        return run

    monkeypatch.setattr(candidates_db, 'db', database)
    monkeypatch.setattr(candidates_db.firestore, 'transactional', transactional)
    monkeypatch.setattr(integration_outbox_db, 'db', database)
    monkeypatch.setattr(integration_outbox_db, 'get_firestore_client', lambda: database)
    monkeypatch.setattr(integration_outbox_db.firestore, 'transactional', transactional)
    monkeypatch.setattr(candidate_service, 'account_deletion_blocks_user_work', lambda uid: False)
    candidate_service.clear_workstream_candidate_resolver()
    candidate_service.task_links.clear_workstream_goal_resolver()
    candidate_service.task_links.register_goal_existence_resolver(lambda uid, goal_id: goal_id == 'goal-1')
    yield database
    candidate_service.clear_workstream_candidate_resolver()
    candidate_service.task_links.clear_workstream_goal_resolver()


def task_create_proposal(**overrides):
    payload = {
        'subject_kind': 'task',
        'proposed_action': 'create',
        'task_change': {'description': 'Send the budget', 'owner': 'user', 'due_confidence': 0.9},
        'capture_confidence': 0.95,
        'ownership_confidence': 1,
        'goal_id': 'goal-1',
        'evidence_refs': [{'kind': 'conversation', 'id': 'conversation-1', 'scope': 'canonical'}],
        'source_surface': 'conversation',
    }
    payload.update(overrides)
    return CandidateCreate.model_validate(payload)


def create_record(fake_db, *, now=None, **overrides):
    return candidates_db.create_candidate(
        'user-1',
        task_create_proposal(**overrides),
        idempotency_key='conversation-1:item-1',
        account_generation=3,
        now=now,
    )


def test_no_candidate_is_created_from_a_deleted_conversation(fake_db):
    """The delete can land while a model still judges the proposals, so the write itself reads the marker."""
    arguments = {'idempotency_key': 'conversation-1:item-1', 'account_generation': 3}
    fake_db.rows[('users', 'user-1', 'deleted_conversations', 'conversation-1')] = {'conversation_id': 'conversation-1'}
    before = deepcopy(fake_db.rows)
    with pytest.raises(ConversationEffectSourceChanged):
        candidate_service.create_candidate(
            'user-1', task_create_proposal(), source_conversation_id='conversation-1', **arguments
        )
    assert fake_db.rows == before
    assert candidate_service.create_candidate(
        'user-1', task_create_proposal(), source_conversation_id='conversation-2', **arguments
    )


def test_staged_compatibility_score_is_pending_only(fake_db):
    proposal = task_create_proposal(
        source_surface='legacy_staged',
        evidence_refs=[{'kind': 'external', 'id': 'legacy-staged-row-1', 'scope': 'canonical'}],
    )
    candidate = candidates_db.create_candidate(
        'user-1',
        proposal,
        idempotency_key='legacy-staged:row-1',
        account_generation=3,
    )

    updated = candidates_db.update_candidate_compatibility_score(
        'user-1',
        candidate.candidate_id,
        relevance_score=42,
        account_generation=3,
    )
    assert updated.compatibility is not None
    assert updated.compatibility.relevance_score == 42

    candidates_db.resolve_task_candidate('user-1', candidate.candidate_id, account_generation=3)
    with pytest.raises(candidates_db.CandidateConflictError, match='not an active staged-task'):
        candidates_db.update_candidate_compatibility_score(
            'user-1',
            candidate.candidate_id,
            relevance_score=99,
            account_generation=3,
        )


def evidence_refs(start, stop):
    return [
        {'kind': 'conversation', 'id': f'conversation-{index}', 'scope': 'canonical'} for index in range(start, stop)
    ]


def candidate_paths(fake_db):
    return [path for path in fake_db.rows if candidates_db.CANDIDATES_COLLECTION in path]


def alias_paths(fake_db):
    return [path for path in fake_db.rows if candidates_db.CANDIDATE_IDEMPOTENCY_ALIASES_COLLECTION in path]


def pending_claim_paths(fake_db):
    return [path for path in fake_db.rows if candidates_db.CANDIDATE_PENDING_CLAIMS_COLLECTION in path]


def test_candidate_union_accepts_each_task_arm_and_workstream_create():
    create = task_create_proposal()
    update = task_create_proposal(
        proposed_action='update',
        task_id='task-1',
        task_change={'description': 'Send the revised budget'},
    )
    complete = task_create_proposal(
        proposed_action='complete',
        task_id='task-1',
        task_change={'status': 'completed'},
    )
    cancel = task_create_proposal(
        proposed_action='cancel',
        task_id='task-1',
        task_change={'status': 'cancelled'},
    )
    supersede = task_create_proposal(
        proposed_action='supersede',
        task_id='task-1',
        task_change={'status': 'superseded', 'superseded_by': 'task-2'},
    )
    workstream = CandidateCreate.model_validate(
        {
            'subject_kind': 'workstream',
            'proposed_action': 'create',
            'workstream_proposal': {
                'title': 'Investor follow-up',
                'objective': 'Send the updated note',
                'anchor_task': {'description': 'Draft the updated note'},
            },
            'capture_confidence': 0.8,
            'ownership_confidence': 1,
            'evidence_refs': [{'kind': 'conversation', 'id': 'conversation-1', 'scope': 'canonical'}],
            'source_surface': 'agent',
        }
    )

    assert [item.proposed_action.value for item in (create, update, complete, cancel, supersede, workstream)] == [
        'create',
        'update',
        'complete',
        'cancel',
        'supersede',
        'create',
    ]


@pytest.mark.parametrize(
    'patch',
    [
        {'workstream_proposal': {'title': 'x', 'objective': 'y', 'anchor_task': {'description': 'z'}}},
        {'proposed_action': 'update', 'task_id': None, 'task_change': {'description': 'x'}},
        {'proposed_action': 'complete', 'task_id': 'task-1', 'task_change': {'status': 'active'}},
        {
            'subject_kind': 'workstream',
            'proposed_action': 'update',
            'task_change': None,
            'workstream_proposal': {'title': 'x', 'objective': 'y', 'anchor_task': {'description': 'z'}},
        },
        {'goal_id': 'goal-1', 'task_change': {'description': 'x', 'goal_id': 'goal-1'}},
    ],
)
def test_candidate_union_rejects_mixed_or_invalid_payloads(patch):
    with pytest.raises(ValidationError):
        task_create_proposal(**patch)


def test_candidate_create_and_accept_are_idempotent_and_preserve_envelope(fake_db):
    record = create_record(fake_db, now=datetime(2026, 7, 9, tzinfo=timezone.utc))
    duplicate = create_record(fake_db, now=record.created_at)
    first = candidates_db.resolve_task_candidate(
        'user-1', record.candidate_id, account_generation=3, now=datetime(2026, 7, 10, tzinfo=timezone.utc)
    )
    second = candidates_db.resolve_task_candidate(
        'user-1', record.candidate_id, account_generation=3, now=datetime(2026, 7, 11, tzinfo=timezone.utc)
    )

    assert duplicate.candidate_id == record.candidate_id
    assert first.task_id == second.task_id
    assert first.newly_resolved is True
    assert second.newly_resolved is False
    task_rows = [data for path, data in fake_db.rows.items() if 'action_items' in path]
    assert len(task_rows) == 1
    task = task_rows[0]
    assert task['goal_id'] == 'goal-1'
    assert task['source'] == 'conversation'
    assert task['provenance'][0]['id'] == 'conversation-1'
    assert task['due_confidence'] == 0.9
    assert task['capture_confidence'] == 0.95
    assert task['ownership_confidence'] == 1


def test_task_mutation_preserves_origin_and_merges_provenance(fake_db):
    original = {'kind': 'conversation', 'id': 'conversation-1', 'scope': 'canonical'}
    added = {'kind': 'artifact', 'id': 'artifact-2', 'scope': 'canonical'}
    task_path = ('users', 'user-1', 'action_items', 'task-1')
    fake_db.rows[task_path] = {
        'id': 'task-1',
        'task_id': 'task-1',
        'description': 'Original task',
        'status': 'active',
        'completed': False,
        'goal_id': 'goal-1',
        'workstream_id': 'workstream-1',
        'source': 'manual',
        'provenance': [original],
    }
    candidate = candidates_db.create_candidate(
        'user-1',
        task_create_proposal(
            proposed_action='update',
            task_id='task-1',
            task_change={'description': 'Updated task'},
            source_surface='feedback',
            evidence_refs=[original, added],
        ),
        idempotency_key='feedback:update-task-1',
        account_generation=3,
    )

    first = candidates_db.resolve_task_candidate('user-1', candidate.candidate_id, account_generation=3)
    replay = candidates_db.resolve_task_candidate('user-1', candidate.candidate_id, account_generation=3)
    task = fake_db.rows[task_path]

    assert first.newly_resolved is True
    assert replay.newly_resolved is False
    assert task['description'] == 'Updated task'
    assert task['source'] == 'manual'
    assert task['provenance'] == [original, added]


def test_accepting_task_candidates_invalidates_cached_task_list_pages(fake_db, monkeypatch):
    # GET /v1/action-items serves a cached page until the per-uid list version moves. Accepting
    # writes the task outside database.action_items, so it must move that version itself.
    redis = fakeredis.FakeRedis()
    monkeypatch.setattr(action_items_cache, '_redis', lambda: redis)
    params = {'limit': 100, 'offset': 0, 'completed': False}

    def cached_page_key():
        version = action_items_cache.get_action_items_list_version('user-1')
        return action_items_cache.list_cache_key('user-1', version, params)

    def cache_task_list_page():
        action_items_cache.write_cached_list(cached_page_key(), body={'action_items': []}, etag='W/"old"', ttl=30)

    task_path = ('users', 'user-1', 'action_items', 'task-1')
    fake_db.rows[task_path] = {
        'id': 'task-1',
        'description': 'Send the slides',
        'status': 'active',
        'completed': False,
        'goal_id': 'goal-1',
    }
    create = create_record(fake_db)
    complete = candidates_db.create_candidate(
        'user-1',
        task_create_proposal(proposed_action='complete', task_id='task-1', task_change={'status': 'completed'}),
        idempotency_key='feedback:complete-task-1',
        account_generation=3,
    )

    cache_task_list_page()
    assert action_items_cache.read_cached_list(cached_page_key()) is not None
    created = candidates_db.resolve_task_candidate('user-1', create.candidate_id, account_generation=3)
    assert ('users', 'user-1', 'action_items', created.task_id) in fake_db.rows
    assert action_items_cache.read_cached_list(cached_page_key()) is None

    cache_task_list_page()
    candidates_db.resolve_task_candidate('user-1', complete.candidate_id, account_generation=3)
    assert fake_db.rows[task_path]['completed'] is True
    assert action_items_cache.read_cached_list(cached_page_key()) is None


@pytest.mark.parametrize(
    ('unavailable', 'error'),
    [
        ({'is_locked': True}, candidates_db.CandidateConflictError),
        ({'deleted': True}, candidates_db.CandidateNotFoundError),
        ({'hidden': True}, candidates_db.CandidateNotFoundError),
        # A hidden task answers as one that does not exist before its lock is looked at.
        ({'pre_pairing_quarantined': True, 'is_locked': True}, candidates_db.CandidateNotFoundError),
        ({'home_hidden_reason': 'pre_account_untrusted_capture'}, candidates_db.CandidateNotFoundError),
    ],
)
def test_candidate_resolution_preserves_unavailable_task(fake_db, unavailable, error):
    task = {'id': 'task-1', 'description': 'Synthetic task', 'status': 'active', **unavailable}
    task_path = ('users', 'user-1', 'action_items', 'task-1')
    fake_db.rows[task_path] = dict(task)
    candidate = candidates_db.create_candidate(
        'user-1',
        task_create_proposal(proposed_action='complete', task_id='task-1', task_change={'status': 'completed'}),
        idempotency_key='synthetic-completion',
        account_generation=3,
    )

    with pytest.raises(error):
        candidates_db.resolve_task_candidate('user-1', candidate.candidate_id, account_generation=3)

    assert fake_db.rows[task_path] == task
    assert candidates_db.get_candidate('user-1', candidate.candidate_id).status == CandidateStatus.pending


def test_candidate_idempotency_key_rejects_a_different_proposal(fake_db):
    create_record(fake_db)

    with pytest.raises(candidates_db.CandidateConflictError):
        candidates_db.create_candidate(
            'user-1',
            task_create_proposal(task_change={'description': 'Send a different budget'}),
            idempotency_key='conversation-1:item-1',
            account_generation=3,
        )


def test_idempotency_alias_normalizes_equivalent_datetime_offsets(fake_db):
    first_proposal = task_create_proposal(
        task_change={
            'description': 'Send the budget',
            'owner': 'user',
            'due_at': datetime(2026, 7, 15, 15, tzinfo=timezone.utc),
            'due_confidence': 0.9,
        }
    )
    equivalent_offset_proposal = task_create_proposal(
        task_change={
            'description': 'Send the budget',
            'owner': 'user',
            'due_at': datetime(2026, 7, 15, 11, tzinfo=timezone(timedelta(hours=-4))),
            'due_confidence': 0.9,
        }
    )

    first = candidates_db.create_candidate(
        'user-1',
        first_proposal,
        idempotency_key='conversation:same-request',
        account_generation=3,
    )
    replay = candidates_db.create_candidate(
        'user-1',
        equivalent_offset_proposal,
        idempotency_key='conversation:same-request',
        account_generation=3,
    )

    assert replay.candidate_id == first.candidate_id
    assert len(candidate_paths(fake_db)) == 1
    assert len(alias_paths(fake_db)) == 1


def test_exact_pending_task_creates_coalesce_across_sources_and_alias_each_request(fake_db):
    due_utc = datetime(2026, 7, 15, 15, tzinfo=timezone.utc)
    first_proposal = task_create_proposal(
        task_change={
            'description': 'Send the budget',
            'owner': 'user',
            'due_at': due_utc,
            'due_confidence': 0.8,
            'priority': 'low',
        },
        capture_confidence=0.81,
        ownership_confidence=0.82,
        evidence_refs=evidence_refs(0, 1),
        source_surface='conversation',
    )
    first = candidates_db.create_candidate(
        'user-1',
        first_proposal,
        idempotency_key='conversation:request-1',
        account_generation=3,
    )
    second = candidates_db.create_candidate(
        'user-1',
        task_create_proposal(
            task_change={
                'description': '  SEND THE BUDGET  ',
                'owner': 'user',
                'due_at': datetime(2026, 7, 15, 11, tzinfo=timezone(timedelta(hours=-4))),
                'due_confidence': 1,
                'priority': 'high',
            },
            capture_confidence=0.96,
            ownership_confidence=0.98,
            evidence_refs=evidence_refs(1, 2),
            source_surface='screen',
        ),
        idempotency_key='screen:request-2',
        account_generation=3,
    )
    weaker = candidates_db.create_candidate(
        'user-1',
        task_create_proposal(
            task_change={
                'description': 'Send the budget',
                'owner': 'user',
                'due_at': due_utc,
                'due_confidence': 0.4,
                'priority': 'low',
            },
            capture_confidence=0.5,
            ownership_confidence=0.5,
            evidence_refs=evidence_refs(2, 3),
            source_surface='agent',
        ),
        idempotency_key='agent:request-3',
        account_generation=3,
    )
    replay = candidates_db.create_candidate(
        'user-1',
        first_proposal,
        idempotency_key='conversation:request-1',
        account_generation=3,
    )

    assert second.candidate_id == first.candidate_id
    assert replay.candidate_id == first.candidate_id
    assert second.capture_confidence == 0.96
    assert replay.capture_confidence == 0.96
    assert second.ownership_confidence == 0.98
    assert second.task_change is not None
    assert second.task_change.due_confidence == 1
    assert second.task_change.priority is not None
    assert second.task_change.priority.value == 'high'
    assert weaker.task_change is not None
    assert weaker.task_change.due_confidence == 1
    assert weaker.task_change.priority is not None
    assert weaker.task_change.priority.value == 'high'
    assert replay.task_change is not None
    assert replay.task_change.due_confidence == 1
    assert replay.task_change.priority is not None
    assert replay.task_change.priority.value == 'high'
    assert [evidence.id for evidence in second.evidence_refs] == ['conversation-0', 'conversation-1']
    assert [evidence.id for evidence in replay.evidence_refs] == ['conversation-0', 'conversation-1', 'conversation-2']
    assert len(candidate_paths(fake_db)) == 1
    assert len(alias_paths(fake_db)) == 3
    assert len(pending_claim_paths(fake_db)) == 1


def test_fresh_high_confidence_capture_replaces_stale_low_confidence_pending_claim(fake_db):
    captured_at = datetime(2026, 6, 1, tzinfo=timezone.utc)
    proposal = task_create_proposal(
        capture_confidence=0.4,
        ownership_confidence=0.4,
        evidence_refs=evidence_refs(0, 1),
    )
    stale = candidates_db.create_candidate(
        'user-1',
        proposal,
        idempotency_key='capture:stale-low-confidence',
        account_generation=3,
        now=captured_at,
    )
    refreshed_at = captured_at + candidates_db.SUGGESTION_TTL + timedelta(days=1)
    fresh = candidates_db.create_candidate(
        'user-1',
        task_create_proposal(
            capture_confidence=0.95,
            ownership_confidence=0.95,
            evidence_refs=evidence_refs(1, 2),
            source_surface='screen',
        ),
        idempotency_key='capture:fresh-high-confidence',
        account_generation=3,
        now=refreshed_at,
    )
    stale_replay = candidates_db.create_candidate(
        'user-1',
        proposal,
        idempotency_key='capture:stale-low-confidence',
        account_generation=3,
        now=refreshed_at,
    )

    assert fresh.candidate_id != stale.candidate_id
    assert stale_replay.candidate_id == stale.candidate_id
    assert fresh.created_at == refreshed_at
    assert fresh.capture_confidence == 0.95
    assert len(candidate_paths(fake_db)) == 2
    assert len(alias_paths(fake_db)) == 2
    claim = fake_db.rows[pending_claim_paths(fake_db)[0]]
    assert claim['candidate_id'] == fresh.candidate_id


def test_a_lapsed_pending_claim_is_not_reused_for_a_later_capture(fake_db):
    """A suggestion the user never saw must not swallow the next one.

    A pending Candidate stops being readable once its two-day window closes, so
    merging a fresh capture into a lapsed one stores a proposal the Suggested
    surface will never show — the shape INV-TASK-2 forbids.
    """
    captured_at = datetime(2026, 6, 1, tzinfo=timezone.utc)
    lapsed = candidates_db.create_candidate(
        'user-1',
        task_create_proposal(evidence_refs=evidence_refs(0, 1)),
        idempotency_key='capture:first-mention',
        account_generation=3,
        now=captured_at,
    )
    heard_again_at = captured_at + candidates_db.SUGGESTION_TTL + timedelta(hours=1)
    reproposed = candidates_db.create_candidate(
        'user-1',
        task_create_proposal(evidence_refs=evidence_refs(1, 2), source_surface='screen'),
        idempotency_key='capture:second-mention',
        account_generation=3,
        now=heard_again_at,
    )

    assert candidates_db.candidate_has_lapsed(lapsed, now=heard_again_at)
    assert reproposed.candidate_id != lapsed.candidate_id
    assert not candidates_db.candidate_has_lapsed(reproposed, now=heard_again_at)
    assert reproposed.created_at == heard_again_at
    assert reproposed.expires_at == heard_again_at + candidates_db.SUGGESTION_TTL
    assert len(candidate_paths(fake_db)) == 2
    claim = fake_db.rows[pending_claim_paths(fake_db)[0]]
    assert claim['candidate_id'] == reproposed.candidate_id


@pytest.mark.parametrize('accepted', [False, True])
@pytest.mark.parametrize('stored', [None, []])
def test_the_same_words_over_an_unreadable_candidate_get_a_new_one(fake_db, accepted, stored):
    old = candidates_db.create_candidate(
        'user-1', task_create_proposal(), idempotency_key='capture:first', account_generation=3
    )
    if accepted:
        candidates_db.resolve_task_candidate('user-1', old.candidate_id, account_generation=3)
    old_path = ('users', 'user-1', 'candidates', old.candidate_id)
    fake_db.rows[old_path]['evidence_refs'] = stored
    before = deepcopy(fake_db.rows)

    def capture(key):
        return candidates_db.create_candidate(
            'user-1', task_create_proposal(evidence_refs=evidence_refs(1, 2)), idempotency_key=key, account_generation=3
        )

    fresh = capture('capture:second')
    assert fresh.candidate_id != old.candidate_id and fresh.status == CandidateStatus.pending
    assert {path: fake_db.rows[path] for path in before if path not in pending_claim_paths(fake_db)} == {
        path: row for path, row in before.items() if path not in pending_claim_paths(fake_db)
    }
    assert fake_db.rows[pending_claim_paths(fake_db)[0]]['candidate_id'] == fresh.candidate_id
    assert capture('capture:second').candidate_id == capture('capture:third').candidate_id == fresh.candidate_id


def test_a_live_pending_claim_is_still_reused_within_its_window(fake_db):
    captured_at = datetime(2026, 6, 1, tzinfo=timezone.utc)
    first = candidates_db.create_candidate(
        'user-1',
        task_create_proposal(evidence_refs=evidence_refs(0, 1)),
        idempotency_key='capture:first-mention',
        account_generation=3,
        now=captured_at,
    )
    heard_again_at = captured_at + candidates_db.SUGGESTION_TTL - timedelta(hours=1)
    merged = candidates_db.create_candidate(
        'user-1',
        task_create_proposal(evidence_refs=evidence_refs(1, 2), source_surface='screen'),
        idempotency_key='capture:second-mention',
        account_generation=3,
        now=heard_again_at,
    )

    assert merged.candidate_id == first.candidate_id
    assert [evidence.id for evidence in merged.evidence_refs] == ['conversation-0', 'conversation-1']
    assert len(candidate_paths(fake_db)) == 1


def test_pending_candidate_evidence_union_is_stable_deduplicated_and_capped(fake_db):
    first = candidates_db.create_candidate(
        'user-1',
        task_create_proposal(evidence_refs=evidence_refs(0, 15)),
        idempotency_key='capture:first',
        account_generation=3,
    )
    merged = candidates_db.create_candidate(
        'user-1',
        task_create_proposal(evidence_refs=evidence_refs(10, 30), source_surface='screen'),
        idempotency_key='capture:second',
        account_generation=3,
    )

    assert merged.candidate_id == first.candidate_id
    assert [evidence.id for evidence in merged.evidence_refs] == [
        f'conversation-{index}' for index in range(candidates_db.MAX_CANDIDATE_EVIDENCE_REFS)
    ]


@pytest.mark.parametrize(
    'changed',
    [
        {'task_change': {'description': 'Send a different budget', 'owner': 'user'}},
        {'task_change': {'description': 'Send the budget', 'owner': 'other'}},
        {
            'task_change': {
                'description': 'Send the budget',
                'owner': 'user',
                'due_at': datetime(2026, 7, 16, tzinfo=timezone.utc),
            }
        },
        {'task_change': {'description': 'Send the budget', 'owner': 'user', 'recurrence_rule': 'FREQ=WEEKLY'}},
        {'task_change': {'description': 'Send the budget', 'owner': 'user', 'recurrence_parent_id': 'task-parent'}},
        {'goal_id': 'goal-2'},
        {'workstream_id': 'workstream-2'},
    ],
)
def test_pending_semantic_identity_keeps_distinct_task_intent_separate(fake_db, changed):
    first = candidates_db.create_candidate(
        'user-1',
        task_create_proposal(),
        idempotency_key='capture:base',
        account_generation=3,
    )
    second = candidates_db.create_candidate(
        'user-1',
        task_create_proposal(**changed),
        idempotency_key='capture:changed',
        account_generation=3,
    )

    assert second.candidate_id != first.candidate_id
    assert len(candidate_paths(fake_db)) == 2
    assert len(pending_claim_paths(fake_db)) == 2


def test_resolved_semantic_claim_allows_new_occurrence_but_old_key_replays_old_candidate(fake_db):
    proposal = task_create_proposal()
    first = candidates_db.create_candidate('user-1', proposal, idempotency_key='capture:first', account_generation=3)
    candidates_db.resolve_candidate_without_mutation(
        'user-1',
        first.candidate_id,
        status=CandidateStatus.rejected,
        reason='not_now',
        account_generation=3,
    )

    second = candidates_db.create_candidate('user-1', proposal, idempotency_key='capture:second', account_generation=3)
    replay = candidates_db.create_candidate('user-1', proposal, idempotency_key='capture:first', account_generation=3)

    assert second.candidate_id != first.candidate_id
    assert second.status == CandidateStatus.pending
    assert replay.candidate_id == first.candidate_id
    assert replay.status == CandidateStatus.rejected
    assert (
        next(iter(fake_db.rows[path] for path in pending_claim_paths(fake_db)))['candidate_id'] == second.candidate_id
    )


def test_accepted_active_task_coalesces_exact_cross_source_capture_until_work_closes(fake_db):
    first = candidates_db.create_candidate(
        'user-1',
        task_create_proposal(),
        idempotency_key='conversation:first',
        account_generation=3,
        now=datetime(2026, 7, 9, tzinfo=timezone.utc),
    )
    receipt = candidates_db.resolve_task_candidate(
        'user-1', first.candidate_id, account_generation=3, now=first.created_at
    )
    task_path = ('users', 'user-1', 'action_items', receipt.task_id)
    second_proposal = task_create_proposal(
        task_change={
            'description': 'Send the budget',
            'owner': 'user',
            'due_confidence': 1,
            'priority': 'high',
        },
        capture_confidence=0.99,
        source_surface='screen',
        evidence_refs=[{'kind': 'local_screen', 'id': 'screen-2', 'scope': 'device_local', 'device_id': 'macos_2'}],
    )

    second = candidates_db.create_candidate(
        'user-1',
        second_proposal,
        idempotency_key='screen:second',
        account_generation=3,
        now=datetime(2026, 7, 10, tzinfo=timezone.utc),
    )

    assert second.candidate_id == first.candidate_id
    assert second.status == CandidateStatus.accepted
    assert len(candidate_paths(fake_db)) == 1
    assert len(alias_paths(fake_db)) == 2
    assert {evidence.id for evidence in second.evidence_refs} == {'conversation-1', 'screen-2'}
    assert {evidence['id'] for evidence in fake_db.rows[task_path]['provenance']} == {
        'conversation-1',
        'screen-2',
    }
    assert fake_db.rows[task_path]['capture_confidence'] == 0.99
    assert second.task_change is not None
    assert second.task_change.due_confidence == 1
    assert second.task_change.priority is not None
    assert second.task_change.priority.value == 'high'
    assert fake_db.rows[task_path]['due_confidence'] == 1
    assert fake_db.rows[task_path]['priority'] == 'high'

    weaker = candidates_db.create_candidate(
        'user-1',
        task_create_proposal(
            task_change={
                'description': 'Send the budget',
                'owner': 'user',
                'due_confidence': 0.3,
                'priority': 'low',
            },
            capture_confidence=0.5,
            ownership_confidence=0.5,
            source_surface='agent',
            evidence_refs=evidence_refs(3, 4),
        ),
        idempotency_key='agent:weaker',
        account_generation=3,
    )

    assert weaker.task_change is not None
    assert weaker.task_change.due_confidence == 1
    assert weaker.task_change.priority is not None
    assert weaker.task_change.priority.value == 'high'
    assert fake_db.rows[task_path]['due_confidence'] == 1
    assert fake_db.rows[task_path]['priority'] == 'high'

    fake_db.rows[task_path].update(status='completed', completed=True)
    recurrence = candidates_db.create_candidate(
        'user-1',
        second_proposal,
        idempotency_key='screen:after-completion',
        account_generation=3,
    )

    assert recurrence.candidate_id != first.candidate_id
    assert recurrence.status == CandidateStatus.pending
    assert len(candidate_paths(fake_db)) == 2


def test_accepted_task_semantic_edit_releases_the_original_claim(fake_db):
    proposal = task_create_proposal()
    first = candidates_db.create_candidate(
        'user-1', proposal, idempotency_key='conversation:first', account_generation=3
    )
    receipt = candidates_db.resolve_task_candidate('user-1', first.candidate_id, account_generation=3)
    task_path = ('users', 'user-1', 'action_items', receipt.task_id)
    fake_db.rows[task_path]['description'] = 'Send the revised operating plan'

    second = candidates_db.create_candidate(
        'user-1', proposal, idempotency_key='conversation:after-edit', account_generation=3
    )

    assert second.candidate_id != first.candidate_id
    assert second.status == CandidateStatus.pending
    assert len(candidate_paths(fake_db)) == 2


@pytest.mark.parametrize(
    'mark',
    [{'pre_pairing_quarantined': True}, {'home_hidden_reason': 'pre_account_untrusted_capture'}, {'hidden': True}],
)
def test_a_hidden_task_does_not_absorb_a_new_suggestion(fake_db, mark):
    proposal = task_create_proposal()
    first = candidates_db.create_candidate('user-1', proposal, idempotency_key='conversation:1', account_generation=3)
    receipt = candidates_db.resolve_task_candidate('user-1', first.candidate_id, account_generation=3)
    task_path = ('users', 'user-1', 'action_items', receipt.task_id)
    fake_db.rows[task_path].update(mark)
    before = dict(fake_db.rows[task_path])

    second = candidates_db.create_candidate('user-1', proposal, idempotency_key='conversation:2', account_generation=3)

    assert (second.candidate_id != first.candidate_id, second.status) == (True, CandidateStatus.pending)
    assert second.result_task_id is None
    assert fake_db.rows[task_path] == before


def test_concurrent_semantic_creates_produce_one_pending_candidate_and_replay_aliases(fake_db):
    proposal = task_create_proposal()

    def create(index):
        return candidates_db.create_candidate(
            'user-1',
            proposal,
            idempotency_key=f'concurrent:{index}',
            account_generation=3,
        )

    with ThreadPoolExecutor(max_workers=8) as executor:
        records = list(executor.map(create, range(16)))

    assert len({record.candidate_id for record in records}) == 1
    assert len(candidate_paths(fake_db)) == 1
    assert len(alias_paths(fake_db)) == 16
    assert len(pending_claim_paths(fake_db)) == 1


def test_legacy_direct_id_replay_backfills_idempotency_alias(fake_db):
    proposal = task_create_proposal()
    first = candidates_db.create_candidate('user-1', proposal, idempotency_key='legacy:key', account_generation=3)
    for path in alias_paths(fake_db):
        del fake_db.rows[path]

    replay = candidates_db.create_candidate('user-1', proposal, idempotency_key='legacy:key', account_generation=3)

    assert replay.candidate_id == first.candidate_id
    assert len(alias_paths(fake_db)) == 1
    alias = fake_db.rows[alias_paths(fake_db)[0]]
    assert alias['candidate_id'] == first.candidate_id
    assert alias['account_generation'] == 3


def test_pending_semantic_claim_is_scoped_to_task_create(fake_db):
    proposal = task_create_proposal(
        proposed_action='update',
        task_id='task-1',
        task_change={'description': 'Send the revised budget'},
    )
    first = candidates_db.create_candidate('user-1', proposal, idempotency_key='update:first', account_generation=3)
    second = candidates_db.create_candidate('user-1', proposal, idempotency_key='update:second', account_generation=3)

    assert first.candidate_id != second.candidate_id
    assert len(candidate_paths(fake_db)) == 2
    assert pending_claim_paths(fake_db) == []


def test_concurrent_accept_creates_one_task_and_one_new_resolution(fake_db):
    record = create_record(fake_db)

    def accept():
        return candidates_db.resolve_task_candidate('user-1', record.candidate_id, account_generation=3)

    with ThreadPoolExecutor(max_workers=8) as executor:
        receipts = list(executor.map(lambda _: accept(), range(16)))

    assert sum(receipt.newly_resolved for receipt in receipts) == 1
    assert len({receipt.task_id for receipt in receipts}) == 1
    assert len([path for path in fake_db.rows if 'action_items' in path]) == 1


def test_reject_and_expire_are_idempotent_and_generation_safe(fake_db):
    record = create_record(fake_db)
    with pytest.raises(candidates_db.CandidateGenerationMismatchError):
        candidates_db.resolve_task_candidate('user-1', record.candidate_id, account_generation=4)

    first = candidates_db.resolve_candidate_without_mutation(
        'user-1',
        record.candidate_id,
        status=CandidateStatus.rejected,
        reason='not_mine',
        account_generation=3,
    )
    second = candidates_db.resolve_candidate_without_mutation(
        'user-1',
        record.candidate_id,
        status=CandidateStatus.rejected,
        reason='not_mine',
        account_generation=3,
    )
    assert first.newly_resolved is True
    assert second.newly_resolved is False
    with pytest.raises(candidates_db.CandidateConflictError):
        candidates_db.resolve_candidate_without_mutation(
            'user-1',
            record.candidate_id,
            status=CandidateStatus.expired,
            reason=None,
            account_generation=3,
        )


def test_legacy_promotion_claim_fences_concurrent_rejection_and_is_retryable(fake_db):
    record = create_record(fake_db)
    token = candidates_db.claim_candidate_for_legacy_promotion('user-1', record.candidate_id, account_generation=3)
    resumed_token = candidates_db.claim_candidate_for_legacy_promotion(
        'user-1', record.candidate_id, account_generation=3, resume_active_claim=True
    )

    assert resumed_token == token
    with pytest.raises(candidates_db.CandidateConflictError):
        candidates_db.claim_candidate_for_legacy_promotion('user-1', record.candidate_id, account_generation=3)
    with pytest.raises(candidates_db.CandidateConflictError):
        candidates_db.resolve_candidate_without_mutation(
            'user-1',
            record.candidate_id,
            status=CandidateStatus.rejected,
            reason='concurrent_reject',
            account_generation=3,
        )

    candidates_db.begin_candidate_legacy_promotion(
        'user-1',
        record.candidate_id,
        account_generation=3,
        claim_token=token,
        result_task_id='task-legacy',
    )

    resolved = candidates_db.reconcile_migrated_candidate(
        'user-1',
        record.candidate_id,
        status=CandidateStatus.accepted,
        account_generation=3,
        result_task_id='task-legacy',
        reason='legacy_promoted',
        claim_token=token,
    )

    assert resolved.status == CandidateStatus.accepted
    assert resolved.result_task_id == 'task-legacy'
    claim = fake_db.rows[('users', 'user-1', 'candidate_resolution_claims', record.candidate_id)]
    assert claim['status'] == 'consumed'


def test_mutation_started_fence_survives_lease_and_recovers_crash_after_legacy_write(fake_db):
    record = create_record(fake_db)
    start = datetime(2026, 7, 9, 12, tzinfo=timezone.utc)
    first_token = candidates_db.claim_candidate_for_legacy_promotion(
        'user-1', record.candidate_id, account_generation=3, now=start, lease_seconds=60
    )
    reserved_task_id = candidates_db.task_id_for_candidate('user-1', 3, record.candidate_id)
    candidates_db.begin_candidate_legacy_promotion(
        'user-1',
        record.candidate_id,
        account_generation=3,
        claim_token=first_token,
        result_task_id=reserved_task_id,
        now=start,
        lease_seconds=60,
    )
    task_path = ('users', 'user-1', 'action_items', reserved_task_id)
    fake_db.rows[task_path] = {'id': reserved_task_id, 'description': 'Send the budget'}

    recovery_time = start + timedelta(minutes=2)
    with pytest.raises(candidates_db.CandidateConflictError):
        candidates_db.resolve_candidate_without_mutation(
            'user-1',
            record.candidate_id,
            status=CandidateStatus.rejected,
            reason='concurrent_reject_after_lease',
            account_generation=3,
            now=recovery_time,
        )

    recovery_token = candidates_db.claim_candidate_for_legacy_promotion(
        'user-1',
        record.candidate_id,
        account_generation=3,
        now=recovery_time,
        lease_seconds=60,
    )
    claim_path = ('users', 'user-1', 'candidate_resolution_claims', record.candidate_id)
    claim = fake_db.rows[claim_path]
    assert recovery_token != first_token
    assert claim['phase'] == 'mutation_started'
    assert claim['result_task_id'] == reserved_task_id

    with pytest.raises(candidates_db.CandidateConflictError):
        candidates_db.reconcile_migrated_candidate(
            'user-1',
            record.candidate_id,
            status=CandidateStatus.accepted,
            account_generation=3,
            result_task_id=reserved_task_id,
            claim_token=first_token,
            resolved_at=recovery_time,
        )

    recovered_task_id = candidates_db.begin_candidate_legacy_promotion(
        'user-1',
        record.candidate_id,
        account_generation=3,
        claim_token=recovery_token,
        result_task_id='newly-planned-task-must-not-replace-reservation',
        now=recovery_time,
        lease_seconds=60,
    )
    assert recovered_task_id.task_id == reserved_task_id
    assert recovered_task_id.kind == 'create'
    resolved = candidates_db.reconcile_migrated_candidate(
        'user-1',
        record.candidate_id,
        status=CandidateStatus.accepted,
        account_generation=3,
        result_task_id=reserved_task_id,
        claim_token=recovery_token,
        resolved_at=recovery_time,
    )

    assert resolved.status == CandidateStatus.accepted
    assert resolved.result_task_id == reserved_task_id
    assert fake_db.rows[claim_path]['status'] == 'consumed'
    assert len([path for path in fake_db.rows if 'action_items' in path]) == 1


def test_begin_revalidates_preferred_existing_task_after_concurrent_delete(fake_db):
    record = create_record(fake_db)
    preferred_id = 'task-existing'
    preferred_path = ('users', 'user-1', 'action_items', preferred_id)
    fake_db.rows[preferred_path] = {
        'id': preferred_id,
        'description': 'Send the budget',
        'completed': False,
        'status': 'active',
    }
    token = candidates_db.claim_candidate_for_legacy_promotion('user-1', record.candidate_id, account_generation=3)
    # The router observed this row as active, but the user deleted it before
    # the reservation transaction read it.
    fake_db.rows[preferred_path]['deleted'] = True
    fallback_id = candidates_db.task_id_for_candidate('user-1', 3, record.candidate_id)

    reservation = candidates_db.begin_candidate_legacy_promotion(
        'user-1',
        record.candidate_id,
        account_generation=3,
        claim_token=token,
        result_task_id=fallback_id,
        preferred_existing_task_id=preferred_id,
    )

    assert reservation.task_id == fallback_id
    assert reservation.kind == 'create'
    assert reservation.task_id != preferred_id
    claim = fake_db.rows[('users', 'user-1', 'candidate_resolution_claims', record.candidate_id)]
    assert claim['reservation_kind'] == 'create'


def test_begin_atomically_reserves_still_active_preferred_task(fake_db):
    record = create_record(fake_db)
    preferred_id = 'task-existing'
    fake_db.rows[('users', 'user-1', 'action_items', preferred_id)] = {
        'id': preferred_id,
        'description': 'Send the budget',
        'completed': False,
        'status': 'active',
    }
    token = candidates_db.claim_candidate_for_legacy_promotion('user-1', record.candidate_id, account_generation=3)

    reservation = candidates_db.begin_candidate_legacy_promotion(
        'user-1',
        record.candidate_id,
        account_generation=3,
        claim_token=token,
        result_task_id=candidates_db.task_id_for_candidate('user-1', 3, record.candidate_id),
        preferred_existing_task_id=preferred_id,
    )

    assert reservation == candidates_db.LegacyPromotionReservation(task_id=preferred_id, kind='existing')
    claim = fake_db.rows[('users', 'user-1', 'candidate_resolution_claims', record.candidate_id)]
    assert claim['result_task_id'] == preferred_id
    assert claim['reservation_kind'] == 'existing'


def test_expired_legacy_promotion_claim_gets_new_owner(fake_db):
    record = create_record(fake_db)
    start = datetime(2026, 7, 9, 12, tzinfo=timezone.utc)
    first = candidates_db.claim_candidate_for_legacy_promotion(
        'user-1', record.candidate_id, account_generation=3, now=start, lease_seconds=60
    )
    second = candidates_db.claim_candidate_for_legacy_promotion(
        'user-1',
        record.candidate_id,
        account_generation=3,
        now=start.replace(minute=2),
        lease_seconds=60,
    )

    assert second != first
    with pytest.raises(candidates_db.CandidateConflictError):
        candidates_db.reconcile_migrated_candidate(
            'user-1',
            record.candidate_id,
            status=CandidateStatus.accepted,
            account_generation=3,
            result_task_id='task-legacy',
            claim_token=first,
        )


@pytest.mark.parametrize('workflow_mode', ['off', 'shadow', 'write', 'read'])
def test_candidate_writes_are_universal_and_ignore_retired_workflow_mode(fake_db, workflow_mode):
    fake_db.rows[('users', 'user-1', 'task_intelligence_control', 'state')]['workflow_mode'] = workflow_mode
    record = create_record(fake_db)
    assert record.candidate_id is not None


def test_generation_rollover_fences_acceptance_inside_transaction(fake_db):
    record = create_record(fake_db)
    fake_db.rows[('users', 'user-1', 'task_intelligence_control', 'state')]['account_generation'] = 4

    with pytest.raises(candidates_db.CandidateGenerationMismatchError):
        candidates_db.resolve_task_candidate('user-1', record.candidate_id, account_generation=3)

    assert candidates_db.get_candidate('user-1', record.candidate_id).status == CandidateStatus.pending
    assert not [path for path in fake_db.rows if 'action_items' in path]


def test_task_candidate_validates_final_existing_links_and_fences_races(fake_db, monkeypatch):
    task_path = ('users', 'user-1', 'action_items', 'task-1')
    fake_db.rows[task_path] = {
        'id': 'task-1',
        'description': 'Send the budget',
        'completed': False,
        'status': 'active',
        'goal_id': 'goal-1',
        'workstream_id': 'workstream-1',
    }
    monkeypatch.setattr(
        candidate_service.action_items_db,
        'get_action_item',
        lambda uid, task_id: deepcopy(fake_db.rows[task_path]),
    )
    candidate_service.task_links.register_workstream_goal_resolver(
        lambda uid, workstream_id: 'goal-1' if workstream_id == 'workstream-1' else None
    )
    candidate_service.task_links.register_goal_existence_resolver(lambda uid, goal_id: goal_id == 'goal-1')
    valid = candidates_db.create_candidate(
        'user-1',
        task_create_proposal(
            proposed_action='update',
            task_id='task-1',
            task_change={'due_confidence': 0.8},
            goal_id=None,
        ),
        idempotency_key='update-valid',
        account_generation=3,
    )
    candidate_service.accept_candidate('user-1', valid.candidate_id, account_generation=3)
    assert fake_db.rows[task_path]['goal_id'] == 'goal-1'
    assert fake_db.rows[task_path]['workstream_id'] == 'workstream-1'

    invalid = candidates_db.create_candidate(
        'user-1',
        task_create_proposal(
            proposed_action='update',
            task_id='task-1',
            task_change={'description': 'Send the revised budget'},
            goal_id='goal-2',
        ),
        idempotency_key='update-invalid',
        account_generation=3,
    )
    with pytest.raises(candidate_service.task_links.TaskLinkValidationError):
        candidate_service.accept_candidate('user-1', invalid.candidate_id, account_generation=3)
    assert fake_db.rows[task_path]['description'] == 'Send the budget'

    race = candidates_db.create_candidate(
        'user-1',
        task_create_proposal(
            proposed_action='update',
            task_id='task-1',
            task_change={'description': 'Send the final budget'},
            goal_id=None,
        ),
        idempotency_key='update-race',
        account_generation=3,
    )

    def stale_read(uid, task_id):
        snapshot = deepcopy(fake_db.rows[task_path])
        fake_db.rows[task_path]['goal_id'] = 'goal-raced'
        return snapshot

    monkeypatch.setattr(candidate_service.action_items_db, 'get_action_item', stale_read)
    with pytest.raises(candidates_db.CandidateConflictError):
        candidate_service.accept_candidate('user-1', race.candidate_id, account_generation=3)


def test_description_update_reloads_as_task_change_and_applies(fake_db, monkeypatch):
    task_path = ('users', 'user-1', 'action_items', 'task-description')
    fake_db.rows[task_path] = {
        'id': 'task-description',
        'description': 'Send the budget',
        'completed': False,
        'status': 'active',
    }
    monkeypatch.setattr(
        candidate_service.action_items_db,
        'get_action_item',
        lambda uid, task_id: deepcopy(fake_db.rows[task_path]),
    )
    record = candidates_db.create_candidate(
        'user-1',
        task_create_proposal(
            proposed_action='update',
            task_id='task-description',
            task_change={'description': 'Send the revised budget'},
            goal_id=None,
        ),
        idempotency_key='description-update',
        account_generation=3,
    )

    candidate_service.accept_candidate('user-1', record.candidate_id, account_generation=3)

    assert fake_db.rows[task_path]['description'] == 'Send the revised budget'


def test_workstream_candidate_is_invisible_until_resolver_registered(fake_db):
    proposal = CandidateCreate.model_validate(
        {
            'subject_kind': 'workstream',
            'proposed_action': 'create',
            'workstream_proposal': {
                'title': 'Investor follow-up',
                'objective': 'Send the updated note',
                'anchor_task': {'description': 'Draft the note'},
            },
            'capture_confidence': 0.8,
            'ownership_confidence': 1,
            'evidence_refs': [{'kind': 'conversation', 'id': 'conversation-1', 'scope': 'canonical'}],
            'source_surface': 'agent',
        }
    )
    record = candidates_db.create_candidate('user-1', proposal, idempotency_key='ws-1', account_generation=3)

    with pytest.raises(candidates_db.WorkstreamCandidateResolverUnavailableError):
        candidate_service.accept_candidate('user-1', record.candidate_id, account_generation=3)


def test_integration_outbox_dispatches_once_and_retry_observes_completion(fake_db, monkeypatch):
    record = create_record(fake_db)
    dispatched = []

    async def sync(uid, task, **kwargs):
        dispatched.append(task['id'])
        return {'synced': True}, 'accepted', None

    monkeypatch.setattr(candidate_service.action_items_db, 'get_action_item', lambda uid, task_id: {'id': task_id})
    monkeypatch.setattr(candidate_service, 'auto_sync_action_item_with_outcome', sync)
    monkeypatch.setattr(candidate_service, 'submit_with_context', lambda executor, function: function())

    first = candidate_service.accept_candidate('user-1', record.candidate_id, account_generation=3)
    second = candidate_service.accept_candidate('user-1', record.candidate_id, account_generation=3)

    assert first.newly_resolved is True
    assert second.newly_resolved is False
    assert dispatched == [first.task_id]
    outbox = next(data for path, data in fake_db.rows.items() if 'candidate_integration_outbox' in path)
    assert outbox['status'] == 'completed'
    assert outbox['attempt_count'] == 1


def test_accept_schedules_integration_without_waiting_for_the_provider(fake_db, monkeypatch):
    record = create_record(fake_db)
    calls = []

    async def sync(uid, task, **kwargs):
        calls.append(task['id'])
        return {'synced': True}, 'accepted', None

    monkeypatch.setattr(candidate_service.action_items_db, 'get_action_item', lambda uid, task_id: {'id': task_id})
    monkeypatch.setattr(candidate_service, 'auto_sync_action_item_with_outcome', sync)
    monkeypatch.setattr(candidate_service, 'submit_with_context', lambda executor, function: None)

    candidate_service.accept_candidate('user-1', record.candidate_id, account_generation=3)

    assert calls == []
    outbox = next(data for path, data in fake_db.rows.items() if 'candidate_integration_outbox' in path)
    assert outbox['status'] == 'processing'
    assert outbox['attempt_count'] == 1


def test_failed_integration_outbox_is_retryable_without_reaccepting_task(fake_db):
    record = create_record(fake_db)
    candidates_db.resolve_task_candidate('user-1', record.candidate_id, account_generation=3)

    first_lease = integration_outbox_db.claim_candidate_integration_dispatch(
        'user-1', record.candidate_id, account_generation=3
    )
    assert first_lease is not None
    assert (
        integration_outbox_db.claim_candidate_integration_dispatch('user-1', record.candidate_id, account_generation=3)
        is None
    )
    assert integration_outbox_db.complete_candidate_integration_dispatch(
        'user-1',
        record.candidate_id,
        account_generation=3,
        lease_token=first_lease,
        succeeded=False,
    )
    assert (
        integration_outbox_db.claim_candidate_integration_dispatch('user-1', record.candidate_id, account_generation=3)
        is not None
    )
    outbox = next(data for path, data in fake_db.rows.items() if 'candidate_integration_outbox' in path)
    assert outbox['attempt_count'] == 2


def test_unsynced_integration_result_stays_retryable(fake_db, monkeypatch):
    record = create_record(fake_db)

    async def unsynced(uid, task, **kwargs):
        return {'synced': False, 'platform': 'todoist', 'error': 'temporary'}, 'in_doubt', None

    monkeypatch.setattr(candidate_service.action_items_db, 'get_action_item', lambda uid, task_id: {'id': task_id})
    monkeypatch.setattr(candidate_service, 'auto_sync_action_item_with_outcome', unsynced)
    monkeypatch.setattr(candidate_service, 'submit_with_context', lambda executor, function: function())

    candidate_service.accept_candidate('user-1', record.candidate_id, account_generation=3)

    outbox = next(data for path, data in fake_db.rows.items() if 'candidate_integration_outbox' in path)
    assert outbox['status'] == 'failed'


def test_drain_recovers_crash_after_accept_commit(fake_db, monkeypatch):
    record = create_record(fake_db)
    receipt = candidates_db.resolve_task_candidate('user-1', record.candidate_id, account_generation=3)
    dispatched = []

    async def sync(uid, task, **kwargs):
        dispatched.append(task['id'])
        return {'synced': True}, 'accepted', None

    monkeypatch.setattr(candidate_service.action_items_db, 'get_action_item', lambda uid, task_id: {'id': task_id})
    monkeypatch.setattr(candidate_service, 'auto_sync_action_item_with_outcome', sync)
    monkeypatch.setattr(candidate_service, 'submit_with_context', lambda executor, function: function())
    monkeypatch.setattr(
        integration_outbox_db,
        'list_candidate_integration_dispatches',
        lambda uid, account_generation, limit=100: [
            {
                'candidate_id': record.candidate_id,
                'task_id': receipt.task_id,
                'status': 'pending',
                'account_generation': account_generation,
            }
        ],
    )

    assert candidate_service.drain_candidate_integrations('user-1', account_generation=3) == 1
    assert candidate_service.drain_candidate_integrations('user-1', account_generation=3) == 0
    assert dispatched == [receipt.task_id]


def test_integration_outbox_is_generation_fenced_at_claim_and_completion(fake_db):
    first = create_record(fake_db)
    candidates_db.resolve_task_candidate('user-1', first.candidate_id, account_generation=3)
    control_path = ('users', 'user-1', 'task_intelligence_control', 'state')
    fake_db.rows[control_path]['account_generation'] = 4

    assert (
        integration_outbox_db.claim_candidate_integration_dispatch('user-1', first.candidate_id, account_generation=3)
        is None
    )
    first_outbox = fake_db.rows[('users', 'user-1', 'candidate_integration_outbox', first.candidate_id)]
    assert first_outbox['status'] == 'suppressed'
    assert first_outbox['resolution_reason'] == 'account_generation_mismatch'

    fake_db.rows[control_path]['account_generation'] = 3
    second = candidates_db.create_candidate(
        'user-1',
        task_create_proposal(task_change={'description': 'Send the forecast'}),
        idempotency_key='conversation-1:item-2',
        account_generation=3,
    )
    candidates_db.resolve_task_candidate('user-1', second.candidate_id, account_generation=3)
    second_lease = integration_outbox_db.claim_candidate_integration_dispatch(
        'user-1', second.candidate_id, account_generation=3
    )
    assert second_lease is not None
    fake_db.rows[control_path]['account_generation'] = 4
    integration_outbox_db.complete_candidate_integration_dispatch(
        'user-1',
        second.candidate_id,
        account_generation=3,
        lease_token=second_lease,
        succeeded=True,
    )
    second_outbox = fake_db.rows[('users', 'user-1', 'candidate_integration_outbox', second.candidate_id)]
    assert second_outbox['status'] == 'suppressed'


def test_integration_outbox_rejects_completion_from_an_expired_lease(fake_db):
    record = create_record(fake_db)
    candidates_db.resolve_task_candidate('user-1', record.candidate_id, account_generation=3)
    start = datetime(2026, 7, 9, 12, tzinfo=timezone.utc)
    lease_a = integration_outbox_db.claim_candidate_integration_dispatch(
        'user-1', record.candidate_id, account_generation=3, now=start, lease_seconds=300
    )
    lease_b = integration_outbox_db.claim_candidate_integration_dispatch(
        'user-1',
        record.candidate_id,
        account_generation=3,
        now=start.replace(minute=6),
        lease_seconds=300,
    )

    assert lease_a is not None
    assert lease_b is not None and lease_b != lease_a
    assert (
        integration_outbox_db.complete_candidate_integration_dispatch(
            'user-1',
            record.candidate_id,
            account_generation=3,
            lease_token=lease_a,
            succeeded=True,
        )
        is False
    )
    outbox_path = ('users', 'user-1', 'candidate_integration_outbox', record.candidate_id)
    assert fake_db.rows[outbox_path]['status'] == 'processing'
    assert fake_db.rows[outbox_path]['lease_token'] == lease_b
    assert integration_outbox_db.complete_candidate_integration_dispatch(
        'user-1',
        record.candidate_id,
        account_generation=3,
        lease_token=lease_b,
        succeeded=True,
    )
    assert fake_db.rows[outbox_path]['status'] == 'completed'


def test_poison_integration_item_does_not_block_the_item_behind_it(fake_db, monkeypatch):
    processed: list[str] = []

    def dispatch(uid, candidate_id, task_id, *, account_generation):
        processed.append(candidate_id)
        if candidate_id == 'cand-poison':
            raise RuntimeError('malformed payload')
        return True

    monkeypatch.setattr(candidate_service, '_dispatch_task_integration', dispatch)
    monkeypatch.setattr(
        integration_outbox_db,
        'list_candidate_integration_dispatches',
        lambda uid, account_generation, limit=100: [
            {
                'candidate_id': 'cand-poison',
                'task_id': 'task-poison',
                'status': 'pending',
                'account_generation': account_generation,
                'created_at': datetime(2026, 7, 1, tzinfo=timezone.utc),
            },
            {
                'candidate_id': 'cand-healthy',
                'task_id': 'task-healthy',
                'status': 'pending',
                'account_generation': account_generation,
                'created_at': datetime(2026, 7, 2, tzinfo=timezone.utc),
            },
        ],
    )

    scheduled = candidate_service.drain_candidate_integrations('user-1', account_generation=3)
    assert processed == ['cand-poison', 'cand-healthy']
    assert scheduled == 1


def test_integration_poison_reaches_dead_letter_with_error_text(fake_db):
    record = create_record(fake_db)
    candidates_db.resolve_task_candidate('user-1', record.candidate_id, account_generation=3)
    for _ in range(5):
        lease = integration_outbox_db.claim_candidate_integration_dispatch(
            'user-1', record.candidate_id, account_generation=3
        )
        assert lease is not None
        assert integration_outbox_db.complete_candidate_integration_dispatch(
            'user-1',
            record.candidate_id,
            account_generation=3,
            lease_token=lease,
            succeeded=False,
            error_text='canonical hash mismatch',
        )
    outbox = next(data for path, data in fake_db.rows.items() if 'candidate_integration_outbox' in path)
    assert outbox['status'] == 'dead_letter'
    assert outbox['last_error_text'] == 'canonical hash mismatch'
    assert outbox['dead_letter_reason'] == 'integration_failed'
    assert integration_outbox_db.redrive_candidate_integration_dead_letter(
        'user-1', record.candidate_id, account_generation=3
    )
    assert fake_db.rows[('users', 'user-1', 'candidate_integration_outbox', record.candidate_id)]['status'] == 'pending'


def test_claim_dead_letters_in_doubt_without_another_attempt(fake_db):
    record = create_record(fake_db)
    candidates_db.resolve_task_candidate('user-1', record.candidate_id, account_generation=3)
    path = ('users', 'user-1', 'candidate_integration_outbox', record.candidate_id)
    fake_db.rows[path]['status'] = 'failed'
    fake_db.rows[path]['provider_attempt_outcome'] = 'in_doubt'
    fake_db.rows[path]['attempt_count'] = 2

    assert (
        integration_outbox_db.claim_candidate_integration_dispatch('user-1', record.candidate_id, account_generation=3)
        is None
    )

    assert fake_db.rows[path]['status'] == 'dead_letter'
    assert fake_db.rows[path]['dead_letter_reason'] == 'in_doubt'
    assert fake_db.rows[path]['provider_attempt_outcome'] == 'in_doubt'
    assert fake_db.rows[path]['attempt_count'] == 2


def test_claim_dead_letters_a_legacy_failure_with_no_recorded_outcome(fake_db):
    # Pre-migration failed rows never recorded whether the provider accepted the create.
    record = create_record(fake_db)
    candidates_db.resolve_task_candidate('user-1', record.candidate_id, account_generation=3)
    path = ('users', 'user-1', 'candidate_integration_outbox', record.candidate_id)
    fake_db.rows[path]['status'] = 'failed'
    fake_db.rows[path].pop('provider_attempt_outcome', None)
    fake_db.rows[path]['attempt_count'] = 1

    assert (
        integration_outbox_db.claim_candidate_integration_dispatch('user-1', record.candidate_id, account_generation=3)
        is None
    )

    assert fake_db.rows[path]['status'] == 'dead_letter'
    assert fake_db.rows[path]['dead_letter_reason'] == 'in_doubt'
    assert fake_db.rows[path]['attempt_count'] == 1


def test_claim_dead_letters_a_row_past_the_attempt_budget(fake_db):
    record = create_record(fake_db)
    candidates_db.resolve_task_candidate('user-1', record.candidate_id, account_generation=3)
    path = ('users', 'user-1', 'candidate_integration_outbox', record.candidate_id)
    fake_db.rows[path]['status'] = 'failed'
    fake_db.rows[path]['provider_attempt_outcome'] = 'not_sent'
    fake_db.rows[path]['attempt_count'] = integration_outbox_db.CANDIDATE_INTEGRATION_POLICY.max_attempts

    assert (
        integration_outbox_db.claim_candidate_integration_dispatch('user-1', record.candidate_id, account_generation=3)
        is None
    )

    assert fake_db.rows[path]['status'] == 'dead_letter'
    assert fake_db.rows[path]['dead_letter_reason'] == 'attempt_budget_exhausted'
    assert fake_db.rows[path]['attempt_count'] == integration_outbox_db.CANDIDATE_INTEGRATION_POLICY.max_attempts


def test_claim_leaves_a_live_in_doubt_lease_alone(fake_db):
    record = create_record(fake_db)
    candidates_db.resolve_task_candidate('user-1', record.candidate_id, account_generation=3)
    path = ('users', 'user-1', 'candidate_integration_outbox', record.candidate_id)
    fake_db.rows[path]['status'] = 'processing'
    fake_db.rows[path]['provider_attempt_outcome'] = 'in_doubt'
    fake_db.rows[path]['lease_token'] = 'owner'
    fake_db.rows[path]['claimed_at'] = datetime.now(timezone.utc)
    fake_db.rows[path]['attempt_count'] = 1

    assert (
        integration_outbox_db.claim_candidate_integration_dispatch('user-1', record.candidate_id, account_generation=3)
        is None
    )

    assert fake_db.rows[path]['status'] == 'processing'
    assert fake_db.rows[path]['lease_token'] == 'owner'
    assert fake_db.rows[path]['provider_attempt_outcome'] == 'in_doubt'
    assert fake_db.rows[path]['attempt_count'] == 1


def test_claim_exports_a_recorded_external_id_with_its_platform(fake_db):
    record = create_record(fake_db)
    receipt = candidates_db.resolve_task_candidate('user-1', record.candidate_id, account_generation=3)
    path = ('users', 'user-1', 'candidate_integration_outbox', record.candidate_id)
    fake_db.rows[path]['status'] = 'failed'
    fake_db.rows[path]['provider_attempt_outcome'] = 'in_doubt'
    fake_db.rows[path]['external_task_id'] = 'ext-recorded'
    fake_db.rows[path]['export_platform'] = 'todoist'
    fake_db.rows[path]['attempt_count'] = 1

    assert (
        integration_outbox_db.claim_candidate_integration_dispatch('user-1', record.candidate_id, account_generation=3)
        is None
    )

    assert fake_db.rows[path]['status'] == 'completed'
    assert fake_db.rows[path]['external_task_id'] == 'ext-recorded'
    assert fake_db.rows[path]['export_platform'] == 'todoist'
    assert fake_db.rows[path]['provider_attempt_outcome'] == 'accepted'
    assert fake_db.rows[path]['attempt_count'] == 1
    item = fake_db.rows[('users', 'user-1', 'action_items', receipt.task_id)]
    assert item['exported'] is True
    assert item['external_task_id'] == 'ext-recorded'
    assert item['export_platform'] == 'todoist'
    assert isinstance(item['export_date'], datetime)


def test_repeated_acceptance_does_not_resend_an_in_doubt_create(fake_db, monkeypatch):
    record = create_record(fake_db)
    calls = []

    async def sync(uid, task, skip_apple_reminders=False, on_provider_attempt=None):
        if on_provider_attempt is not None:
            assert on_provider_attempt('asana') is True
        calls.append(task['id'])
        return {'synced': False, 'error': 'marker write failed'}, 'in_doubt', 'ext-9'

    monkeypatch.setattr(candidate_service.action_items_db, 'get_action_item', lambda uid, task_id: {'id': task_id})
    monkeypatch.setattr(candidate_service, 'auto_sync_action_item_with_outcome', sync)
    monkeypatch.setattr(candidate_service, 'submit_with_context', lambda executor, function: function())

    candidate_service.accept_candidate('user-1', record.candidate_id, account_generation=3)
    outbox = next(data for path, data in fake_db.rows.items() if path[-2] == 'candidate_integration_outbox')
    assert outbox['status'] == 'failed'
    assert outbox['provider_attempt_outcome'] == 'in_doubt'
    assert outbox['external_task_id'] == 'ext-9'
    assert outbox['export_platform'] == 'asana'
    assert calls == [outbox['task_id']]

    candidate_service.accept_candidate('user-1', record.candidate_id, account_generation=3)

    assert calls == [outbox['task_id']]
    assert outbox['status'] == 'completed'
    item = fake_db.rows[('users', 'user-1', 'action_items', outbox['task_id'])]
    assert item['exported'] is True
    assert item['export_platform'] == 'asana'
    assert item['external_task_id'] == 'ext-9'


def test_drain_does_not_resend_an_in_doubt_row(fake_db, monkeypatch):
    record = create_record(fake_db)
    receipt = candidates_db.resolve_task_candidate('user-1', record.candidate_id, account_generation=3)
    path = ('users', 'user-1', 'candidate_integration_outbox', record.candidate_id)
    fake_db.rows[path]['status'] = 'failed'
    fake_db.rows[path]['provider_attempt_outcome'] = 'in_doubt'
    fake_db.rows[path]['attempt_count'] = 1

    async def sync(*args, **kwargs):
        raise AssertionError('provider called')

    monkeypatch.setattr(candidate_service, 'auto_sync_action_item_with_outcome', sync)
    monkeypatch.setattr(candidate_service, 'submit_with_context', lambda executor, function: function())
    monkeypatch.setattr(
        integration_outbox_db,
        'list_candidate_integration_dispatches',
        lambda uid, account_generation, limit=100: [
            {
                'candidate_id': record.candidate_id,
                'task_id': receipt.task_id,
                'status': 'failed',
                'account_generation': account_generation,
                'provider_attempt_outcome': 'in_doubt',
            }
        ],
    )

    assert candidate_service.drain_candidate_integrations('user-1', account_generation=3) == 0
    assert fake_db.rows[path]['status'] == 'dead_letter'
    assert fake_db.rows[path]['dead_letter_reason'] == 'in_doubt'
    assert fake_db.rows[path]['provider_attempt_outcome'] == 'in_doubt'
    assert fake_db.rows[path]['attempt_count'] == 1


def test_claim_refuses_dead_letter(fake_db):
    record = create_record(fake_db)
    candidates_db.resolve_task_candidate('user-1', record.candidate_id, account_generation=3)
    path = ('users', 'user-1', 'candidate_integration_outbox', record.candidate_id)
    fake_db.rows[path]['status'] = 'dead_letter'
    assert (
        integration_outbox_db.claim_candidate_integration_dispatch('user-1', record.candidate_id, account_generation=3)
        is None
    )


def test_malformed_integration_row_becomes_dead_letter_with_error_text(fake_db, monkeypatch):
    record = create_record(fake_db)
    candidates_db.resolve_task_candidate('user-1', record.candidate_id, account_generation=3)
    monkeypatch.setattr(
        integration_outbox_db,
        'list_candidate_integration_dispatches',
        lambda uid, account_generation, limit=100: [
            {
                'candidate_id': record.candidate_id,
                'status': 'pending',
                'account_generation': account_generation,
            }
        ],
    )
    assert candidate_service.drain_candidate_integrations('user-1', account_generation=3) == 0
    outbox = fake_db.rows[('users', 'user-1', 'candidate_integration_outbox', record.candidate_id)]
    assert outbox['status'] == 'dead_letter'
    assert 'malformed' in (outbox.get('last_error_text') or '')
    assert outbox.get('dead_letter_reason') == 'malformed'


def test_future_available_at_is_not_dispatched(monkeypatch):
    now = datetime.now(timezone.utc)
    future = now + timedelta(hours=1)
    ready_at = now - timedelta(minutes=1)

    class _Snap:
        def __init__(self, payload: dict):
            self._payload = payload

        def to_dict(self):
            return self._payload

    class _Query:
        def where(self, *args, **kwargs):
            return self

        def limit(self, _limit):
            return self

        def stream(self):
            return [
                _Snap(
                    {
                        'candidate_id': 'future',
                        'task_id': 'task-future',
                        'status': 'failed',
                        'account_generation': 3,
                        'available_at': future,
                    }
                ),
                _Snap(
                    {
                        'candidate_id': 'ready',
                        'task_id': 'task-ready',
                        'status': 'pending',
                        'account_generation': 3,
                        'available_at': ready_at,
                    }
                ),
            ]

    class _UserDoc:
        def collection(self, _name):
            return _Query()

    class _Users:
        def document(self, _uid):
            return _UserDoc()

    class _Database:
        def collection(self, _name):
            return _Users()

    # Patch the module binding rather than reaching through the lazy Firestore
    # proxy. Attribute lookup on that proxy constructs a real client before the
    # test replacement can be installed, which is forbidden by the hermetic
    # network guard.
    monkeypatch.setattr(integration_outbox_db, 'db', _Database())
    listed = integration_outbox_db.list_candidate_integration_dispatches('user-1', account_generation=3)
    assert [row['candidate_id'] for row in listed] == ['ready']


def test_drain_does_not_ack_a_failed_complete(fake_db, monkeypatch):
    record = create_record(fake_db)
    receipt = candidates_db.resolve_task_candidate('user-1', record.candidate_id, account_generation=3)
    monkeypatch.setattr(candidate_service.action_items_db, 'get_action_item', lambda uid, task_id: None)
    monkeypatch.setattr(
        integration_outbox_db,
        'list_candidate_integration_dispatches',
        lambda uid, account_generation, limit=100: [
            {
                'candidate_id': record.candidate_id,
                'task_id': receipt.task_id,
                'status': 'pending',
                'account_generation': account_generation,
            }
        ],
    )
    scheduled = candidate_service.drain_candidate_integrations('user-1', account_generation=3)
    assert scheduled == 0
    outbox = fake_db.rows[('users', 'user-1', 'candidate_integration_outbox', record.candidate_id)]
    assert outbox['status'] != 'completed'


def test_integration_duplicate_identity_is_adopted_not_raised(fake_db):
    record = create_record(fake_db)
    first = candidates_db.resolve_task_candidate('user-1', record.candidate_id, account_generation=3)
    second = candidates_db.resolve_task_candidate('user-1', record.candidate_id, account_generation=3)
    assert first.task_id == second.task_id
    outboxes = [data for path, data in fake_db.rows.items() if 'candidate_integration_outbox' in path]
    assert len(outboxes) == 1


@pytest.mark.parametrize('stored_expires_at', [True, False])
def test_the_stored_document_answers_the_deadline_exactly_like_the_record(fake_db, stored_expires_at):
    """The raw-document twin exists so readers that never parse a record can still
    ask the deadline question. It has to answer identically, or a Candidate is live
    on one surface and gone on another."""

    record = create_record(fake_db)
    path = candidate_paths(fake_db)[0]
    stored = deepcopy(fake_db.rows[path])
    if not stored_expires_at:
        # The backlog that predates the deadline carries no `expires_at`; both
        # readers must derive the same one from creation.
        stored.pop('expires_at')
        record = record.model_copy(update={'expires_at': None})

    deadline = record.created_at + candidates_db.SUGGESTION_TTL
    for now in (deadline - timedelta(seconds=1), deadline, deadline + timedelta(days=30)):
        assert candidates_db.stored_candidate_has_lapsed(stored, now=now) == candidates_db.candidate_has_lapsed(
            record, now=now
        ), now

    candidates_db.resolve_task_candidate('user-1', record.candidate_id, account_generation=3)
    resolved = candidates_db.get_candidate('user-1', record.candidate_id)
    resolved_stored = deepcopy(fake_db.rows[path])
    far_future = deadline + timedelta(days=365)
    assert resolved is not None and resolved.status != CandidateStatus.pending
    assert candidates_db.stored_candidate_has_lapsed(resolved_stored, now=far_future) is False
    assert candidates_db.candidate_has_lapsed(resolved, now=far_future) is False


def test_candidate_queries_have_required_firestore_composite_indexes():
    config = json.loads((Path(__file__).resolve().parents[3] / 'firestore.indexes.json').read_text())
    signatures = {
        (
            index['collectionGroup'],
            tuple(field['fieldPath'] for field in index['fields']),
        )
        for index in config['indexes']
    }

    assert ('candidates', ('account_generation', 'created_at', '__name__')) in signatures
    assert ('candidates', ('status', 'account_generation', 'created_at', '__name__')) in signatures
    assert ('candidate_integration_outbox', ('account_generation', 'status', '__name__')) in signatures


def test_accepting_a_task_candidate_with_a_due_date_arms_its_reminder(
    fake_db, monkeypatch, no_deletion_markers, intact_conversation_sources
):
    import utils.notifications as notifications

    scheduled = []
    monkeypatch.setattr(
        notifications,
        'send_action_item_update_message',
        lambda **kwargs: scheduled.append(kwargs),
    )
    monkeypatch.setattr(notifications, 'send_action_item_deletion_message', lambda **kwargs: None)
    monkeypatch.setattr(
        candidate_service.action_items_db,
        'get_action_item',
        lambda uid, task_id: fake_db.rows.get(('users', uid, 'action_items', task_id)),
    )
    # The integration outbox dispatch is a separate concern and talks to Firestore.
    monkeypatch.setattr(candidate_service, '_dispatch_task_integration', lambda *_args, **_kwargs: None)
    due_at = datetime.now(timezone.utc) + timedelta(days=1)
    candidate = candidates_db.create_candidate(
        'user-1',
        task_create_proposal(
            task_change={
                'description': 'Send the budget',
                'owner': 'user',
                'due_confidence': 0.9,
                'due_at': due_at.isoformat(),
            },
        ),
        idempotency_key='accept-with-due-date',
        account_generation=3,
    )

    receipt = candidate_service.accept_candidate('user-1', candidate.candidate_id, account_generation=3)

    assert receipt.task_id
    assert [call['action_item_id'] for call in scheduled] == [receipt.task_id]


@pytest.mark.parametrize(
    'status,completed,deleted',
    [
        ('active', False, False),
        ('cancelled', False, False),
        ('superseded', False, False),
        ('completed', True, False),
        ('active', False, True),
    ],
)
def test_candidate_reminder_uses_saved_task_lifecycle(monkeypatch, status, completed, deleted):
    due_at = datetime(2099, 10, 9, 17, tzinfo=timezone.utc)
    saved = {
        'description': 'Saved task',
        'completed': completed,
        'due_at': due_at,
        'status': status,
        'deleted': deleted,
    }
    calls = []
    monkeypatch.setattr(candidate_service.action_items_db, 'get_action_item', lambda uid, task_id: saved)
    monkeypatch.setattr(candidate_service, 'sync_action_item_reminder', lambda **kwargs: calls.append(kwargs))

    candidate_service._sync_task_reminder('user-1', 'task-1')

    assert calls == [
        {
            'user_id': 'user-1',
            'action_item_id': 'task-1',
            'description': 'Saved task',
            'completed': completed,
            'due_at': due_at,
            'status': status,
            'deleted': deleted,
        }
    ]


def reminder_proposal(**overrides):
    origin = {
        'input_revision': 'synthetic-input-v1',
        'speaker_evidence_revision': 'synthetic-speaker-v1',
        'source_at': '2026-11-01T10:00:00Z',
        'extracted_at': '2026-11-02T10:00:00Z',
    }
    values = dict(
        task_change={
            'description': 'Renew the library card',
            'owner': 'user',
            'due': {
                'kind': 'date',
                'date': '2027-01-15',
                'timezone': 'Asia/Ho_Chi_Minh',
                'expression': 'January fifteenth',
                'year_basis': 'next_future_occurrence',
            },
        },
        reminder_origin=origin,
        evidence_refs=[
            {
                'kind': 'conversation',
                'id': 'synthetic-conversation',
                'scope': 'canonical',
                'transcript_segment_ids': ['synthetic-turn-1'],
            }
        ],
    )
    values.update(overrides)
    return task_create_proposal(**values)


def test_reminder_accept_atomic_creation_receipt_and_wire_precision(fake_db):
    from models.action_item import ActionItemResponse

    candidate = candidates_db.create_candidate(
        'user-1', reminder_proposal(), idempotency_key='synthetic-reminder', account_generation=3
    )
    assert not any('action_items' in path for path in fake_db.rows)
    receipt = candidates_db.resolve_task_candidate('user-1', candidate.candidate_id, account_generation=3)
    row = fake_db.rows[('users', 'user-1', 'action_items', receipt.task_id)]
    assert row['due_at'] is None
    assert row['due']['date'] == '2027-01-15'
    assert row['conversation_id'] == 'synthetic-conversation'
    audit = row['creation_receipt']
    assert audit['actor_id'] == 'user-1'
    assert audit['actor_kind'] == 'authenticated_owner'
    assert audit['revision'] == 1
    assert audit['history_coverage'] == 'reminder_creation_only'
    assert 'description' not in audit
    stored_candidate = candidates_db.get_candidate('user-1', candidate.candidate_id)
    assert stored_candidate.creation_receipt == audit
    outbox = fake_db.rows[('users', 'user-1', 'candidate_integration_outbox', candidate.candidate_id)]
    assert outbox['policy_revision'] == 'explicit-reminders-v1'
    wire = ActionItemResponse.model_validate(row).model_dump(mode='json')
    assert wire['due_at'] is None
    assert wire['due']['kind'] == 'date'
    assert wire['description'] == 'Renew the library card'  # owner-editable text stays exact
    second = candidates_db.resolve_task_candidate('user-1', candidate.candidate_id, account_generation=3)
    assert not second.newly_resolved
    assert fake_db.rows[('users', 'user-1', 'action_items', receipt.task_id)] == row


def test_reminder_retry_identity_preserves_completed_task_and_distinct_events(fake_db):
    proposal = reminder_proposal()
    candidate = candidates_db.create_candidate(
        'user-1', proposal, idempotency_key='synthetic-reminder', account_generation=3
    )
    later_origin = {**proposal.reminder_origin.model_dump(), 'extracted_at': datetime.now(timezone.utc)}
    retried = candidates_db.create_candidate(
        'user-1',
        reminder_proposal(reminder_origin=later_origin),
        idempotency_key='synthetic-reminder',
        account_generation=3,
    )
    assert retried.candidate_id == candidate.candidate_id
    resolved = candidates_db.resolve_task_candidate('user-1', candidate.candidate_id, account_generation=3)
    path = ('users', 'user-1', 'action_items', resolved.task_id)
    fake_db.rows[path].update(description='Manually revised task', completed=True, status='completed')
    before = deepcopy(fake_db.rows[path])
    repeated = candidates_db.create_candidate(
        'user-1',
        reminder_proposal(
            evidence_refs=[
                {
                    'kind': 'conversation',
                    'id': 'synthetic-conversation',
                    'scope': 'canonical',
                    'transcript_segment_ids': ['synthetic-turn-2'],
                }
            ]
        ),
        idempotency_key='synthetic-repeat-44s',
        account_generation=3,
    )
    assert repeated.candidate_id == candidate.candidate_id
    assert fake_db.rows[path] == before
    separate = candidates_db.create_candidate(
        'user-1',
        reminder_proposal(
            evidence_refs=[{'kind': 'conversation', 'id': 'different-synthetic-day', 'scope': 'canonical'}]
        ),
        idempotency_key='synthetic-next-day',
        account_generation=3,
    )
    assert separate.candidate_id != candidate.candidate_id
    other_date = candidates_db.create_candidate(
        'user-1',
        reminder_proposal(
            task_change={
                'description': 'Renew the library card',
                'owner': 'user',
                'due': {'kind': 'date', 'date': '2027-01-16', 'timezone': 'Asia/Ho_Chi_Minh'},
            }
        ),
        idempotency_key='synthetic-other-date',
        account_generation=3,
    )
    assert other_date.candidate_id != candidate.candidate_id


def test_reminder_rollback_suppresses_only_undelivered_owned_intents(fake_db, monkeypatch):
    candidate = candidates_db.create_candidate(
        'user-1', reminder_proposal(), idempotency_key='synthetic-reminder', account_generation=3
    )
    resolved = candidates_db.resolve_task_candidate('user-1', candidate.candidate_id, account_generation=3)
    task_path = ('users', 'user-1', 'action_items', resolved.task_id)
    task_before = deepcopy(fake_db.rows[task_path])
    monkeypatch.setenv('ACTION_ITEM_REMINDER_REDESIGN_ENABLED', 'false')
    assert (
        integration_outbox_db.claim_candidate_integration_dispatch(
            'user-1', candidate.candidate_id, account_generation=3, firestore_client=fake_db
        )
        is None
    )
    outbox = fake_db.rows[('users', 'user-1', 'candidate_integration_outbox', candidate.candidate_id)]
    assert outbox['status'] == 'suppressed'
    assert outbox['resolution_reason'] == 'reminder_policy_disabled'
    assert fake_db.rows[task_path] == task_before
    # Existing tasks/receipts stay readable and accepting the same Candidate stays idempotent.
    assert (
        candidates_db.resolve_task_candidate('user-1', candidate.candidate_id, account_generation=3).task_id
        == resolved.task_id
    )


def test_reminder_rollback_before_provider_attempt_cancels_claimed_intent(fake_db, monkeypatch):
    candidate = candidates_db.create_candidate(
        'user-1', reminder_proposal(), idempotency_key='synthetic-reminder', account_generation=3
    )
    candidates_db.resolve_task_candidate('user-1', candidate.candidate_id, account_generation=3)
    lease = integration_outbox_db.claim_candidate_integration_dispatch(
        'user-1', candidate.candidate_id, account_generation=3, firestore_client=fake_db
    )
    assert lease
    monkeypatch.setenv('ACTION_ITEM_REMINDER_REDESIGN_ENABLED', 'false')
    assert not integration_outbox_db.note_candidate_integration_provider_attempt(
        'user-1', candidate.candidate_id, lease_token=lease, outcome='in_doubt', firestore_client=fake_db
    )
    outbox = fake_db.rows[('users', 'user-1', 'candidate_integration_outbox', candidate.candidate_id)]
    assert outbox['status'] == 'suppressed'
    assert outbox.get('provider_attempt_outcome') == 'not_sent'


def test_reminder_repeats_preserve_each_exact_source_revision(fake_db):
    def proposal(turn):
        return reminder_proposal(
            evidence_refs=[
                {
                    'kind': 'conversation',
                    'id': 'synthetic-conversation',
                    'scope': 'canonical',
                    'transcript_segment_ids': [f'synthetic-turn-{turn}'],
                    'version': f'synthetic-input-{turn}',
                }
            ]
        )

    first = candidates_db.create_candidate(
        'user-1', proposal(1), idempotency_key='synthetic-repeat-1', account_generation=3
    )
    second = candidates_db.create_candidate(
        'user-1', proposal(2), idempotency_key='synthetic-repeat-2', account_generation=3
    )
    assert first.candidate_id == second.candidate_id
    assert [(ref.transcript_segment_ids, ref.version) for ref in second.evidence_refs] == [
        (['synthetic-turn-1'], 'synthetic-input-1'),
        (['synthetic-turn-2'], 'synthetic-input-2'),
    ]
    receipt = candidates_db.resolve_task_candidate('user-1', first.candidate_id, account_generation=3)
    path = ('users', 'user-1', 'action_items', receipt.task_id)
    fake_db.rows[path].update(description='Owner revised this', status='completed', completed=True)
    before = deepcopy(fake_db.rows[path])
    third = candidates_db.create_candidate(
        'user-1', proposal(3), idempotency_key='synthetic-repeat-3', account_generation=3
    )
    assert third.candidate_id == first.candidate_id
    assert len(third.evidence_refs) == 3
    assert third.evidence_refs[2].transcript_segment_ids == ['synthetic-turn-3']
    assert third.evidence_refs[2].version == 'synthetic-input-3'
    assert fake_db.rows[path] == before
