"""A recording Firestore already stores over the builder's size estimate must not park its owner (#27655).

On 2026-12-09 every ``document_too_large`` park in production (466 parks, 44 owners) was refused by the builder's
own estimate before any write was sent. For 29 owners the refused document was a recording Firestore already
held, estimated 0.02% to 4.7% over 1 MiB, and the refused update left it no larger.
"""

from datetime import timedelta

import pytest
from google.api_core.exceptions import InvalidArgument

from config.firestore_size_limit import firestore_size_limit
from database import conversations_v3 as store, conversations_v3_leases as leases
from database.conversations_v3_row_codec import (
    ESTIMATE_MARK,
    HARD_DOCUMENT_LIMIT,
    guard_patch,
    staged_sizes,
)
from utils.conversations.v3 import Conflict, service
from tests.unit.test_conversations_v3_transactions import (  # noqa: F401 -- fixtures
    AT,
    R,
    lifecycle_owner_import,
    strict,
)

PATH = 'users/synthetic/conversations/r'
CARD = R[:-1] + ('c',)
# Two fields, each inside the per-field limit, in a document the estimate puts over 1 MiB.
OVER = {'transcript_segments': 'x' * 800_000, 'audio_files': 'y' * 300_000}
UNDER = {'transcript_segments': 'x' * 800_000, 'audio_files': 'y' * 248_000}


def recording(body, **fields):
    return {'recording': True, 'v3_pending': True, 'v3_pending_since': AT, **body, **fields}


def window(**fields):
    return {
        'id': 'c',
        'status': 'processing',
        'started_at': AT,
        'finished_at': AT + timedelta(minutes=1),
        'v3_recording_ids': ['r'],
        'transcript_segments': [],
        'structured': {},
        **fields,
    }


def commit(strict, stored, row, existing=None):
    strict.rows[R] = dict(stored)
    token = leases.acquire('synthetic', 'builder', firestore_client=strict)
    source = {'id': 'r', **stored, '_v3_revision': 1}
    return store.commit_projection(
        'synthetic', token, {'r': source}, existing or {}, [row], [], firestore_client=strict
    )


def test_the_estimate_stands_aside_only_for_a_document_firestore_already_stores_over_it():
    patch = {'claims': [{'conversation_id': 'c', 'start': AT, 'end': AT}], 'v3_pending': False}
    assert staged_sizes(recording(OVER), PATH)[1] > HARD_DOCUMENT_LIMIT
    assert staged_sizes(recording(UNDER), PATH)[1] <= HARD_DOCUMENT_LIMIT
    # Stored over the estimate: Firestore holds it, so the estimate is wrong for it. Firestore judges the patch.
    assert guard_patch(recording(OVER), patch, PATH) is True
    # Stored within it and still within it after the patch: checked, nothing to report.
    assert guard_patch(recording(UNDER), patch, PATH) is False
    # Stored within it, and the patch takes it over: refused before it is sent, as before, naming the document.
    growth = {'claims': [{'conversation_id': f'c{i}', 'start': AT, 'end': AT} for i in range(40)]}
    with pytest.raises(InvalidArgument) as refused:
        guard_patch(recording(UNDER), growth, PATH)
    assert firestore_size_limit(refused.value) == 'document' and ESTIMATE_MARK in str(refused.value)
    assert service.size_error_document(refused.value) == 'r'


def test_a_source_stored_over_the_estimate_commits_and_is_no_longer_owed(strict, monkeypatch):
    """The 29 owners' shape: the head of the backlog is a long recording stored over the estimate. Before the
    fix this commit raised the estimate's own InvalidArgument on every pass and the owner parked for good."""
    reported = []
    monkeypatch.setattr(store, 'record_fallback', lambda **kw: reported.append(kw))
    commit(strict, recording(OVER), window())
    assert strict.rows[CARD]['id'] == 'c'
    assert strict.rows[R]['v3_pending'] is False
    assert strict.rows[R]['claims'] == [{'conversation_id': 'c', 'start': AT, 'end': AT + timedelta(minutes=1)}]
    assert strict.rows[R]['transcript_segments'] == OVER['transcript_segments']  # the patch touched nothing else
    assert [(kw['from_mode'], kw['to_mode'], kw['reason'], kw['outcome']) for kw in reported] == [
        ('size_estimate', 'firestore_limit', 'document_size_limit', 'recovered')
    ]


def test_a_source_the_patch_itself_takes_over_the_estimate_is_still_refused_before_any_write(strict):
    row = window(_v3_claims={'r': [{'start': AT + timedelta(seconds=i), 'end': AT} for i in range(40)]})
    with pytest.raises(InvalidArgument) as refused:
        commit(strict, recording(UNDER), row)
    assert ESTIMATE_MARK in str(refused.value)
    assert strict.rows[R] == recording(UNDER)  # refused inside the transaction, which then never commits


def test_a_deleted_target_park_says_what_the_tombstoned_id_is_without_naming_it(strict):
    strict.rows[('users', 'synthetic', 'deleted_conversations', 'c')] = {'conversation_id': 'c'}
    with pytest.raises(Conflict, match='^target_deleted$') as parked:
        commit(strict, recording({'v3_pending': False}), window())
    assert parked.value.detail == 'targets=1 new=1 stored=0 patched=0 sources=1 pending_sources=0'
    assert service.redacted_cause(parked.value) == parked.value.detail
    assert CARD not in strict.rows and strict.rows[R] == recording({'v3_pending': False})


def test_an_existing_target_park_says_what_holds_the_new_windows_id_without_naming_it(strict):
    """18 owners parked on ``target_exists`` on 2026-12-09 and the park line said nothing about the stored
    document. The commit already reads it, so the park can say which way the load missed it."""
    stored = {'id': 'c', 'v3_derived': True, 'status': 'completed', 'started_at': AT, 'v3_recording_ids': ['r']}
    strict.rows[CARD] = dict(stored)
    with pytest.raises(Conflict, match='^target_exists$') as parked:
        commit(strict, recording({}), window())
    assert parked.value.detail == (
        'targets=1 derived=1 open=0 deleted=0 discarded=0 same_start=1 fed_by_loaded=1 claimed_by_loaded=0 '
        'near_pending=0'
    )
    assert service.redacted_cause(parked.value) == parked.value.detail
    assert strict.rows[CARD] == stored and strict.rows[R] == recording({})


@pytest.mark.parametrize(
    'doc,source,expected',
    [
        # Not a builder row: neither the claims read nor the time query can return it.
        (
            {'status': 'completed'},
            {},
            'derived=0 open=0 deleted=0 discarded=0 same_start=0 fed_by_loaded=0 claimed_by_loaded=0 near_pending=0',
        ),
        # A loaded recording claims it, so the load read it and dropped it.
        (
            {'v3_derived': True, 'status': 'in_progress', 'started_at': AT + timedelta(hours=5)},
            {'claims': [{'conversation_id': 'c'}]},
            'derived=1 open=1 deleted=0 discarded=0 same_start=0 fed_by_loaded=0 claimed_by_loaded=1 near_pending=0',
        ),
        # Inside the time query of a loaded pending recording (19 minutes after its speech).
        (
            {'v3_derived': True, 'deleted': True, 'discarded': True, 'started_at': AT + timedelta(minutes=20)},
            {'started_at': AT, 'finished_at': AT + timedelta(minutes=1)},
            'derived=1 open=0 deleted=1 discarded=1 same_start=0 fed_by_loaded=0 claimed_by_loaded=0 near_pending=1',
        ),
        # ... and just outside it.
        (
            {'v3_derived': True, 'started_at': AT + timedelta(minutes=22), 'finished_at': AT + timedelta(minutes=23)},
            {'started_at': AT, 'finished_at': AT + timedelta(minutes=1)},
            'derived=1 open=0 deleted=0 discarded=0 same_start=0 fed_by_loaded=0 claimed_by_loaded=0 near_pending=0',
        ),
    ],
)
def test_an_existing_target_detail_tells_the_ways_the_load_can_miss_a_stored_row_apart(doc, source, expected):
    loaded = {'r': recording({}, id='r', **source)}
    assert store._existing_targets({'c': doc}, [window()], loaded) == 'targets=1 ' + expected


@pytest.mark.parametrize(
    'named,by_estimate,expected',
    [
        ('r', True, 'by=estimate doc=recording pending=True claims=2'),
        ('r', False, 'by=firestore doc=recording pending=True claims=2'),
        ('new', True, 'by=estimate doc=row_new sources=1'),
        ('open', True, 'by=estimate doc=row_unlocked sources=2'),
        ('closed', True, 'by=estimate doc=row_locked sources=1'),
        ('elsewhere', False, 'by=firestore doc=other'),
        (None, False, 'by=firestore doc=unnamed'),
    ],
)
def test_a_size_park_says_who_refused_which_kind_of_document_without_naming_it(
    monkeypatch, named, by_estimate, expected
):
    from utils.conversations import lifecycle

    path = f'projects/p/databases/(default)/documents/users/owner-id/conversations/{named}'
    size = f'(1100000 bytes, {ESTIMATE_MARK} 900000 bytes)' if by_estimate else '(1,100,000 bytes)'
    message = f"Document '{path}' cannot be written because its size {size} exceeds the maximum allowed size"
    if named is None:
        message = 'A document cannot be written because it exceeds the maximum allowed size'

    def rejected(*a, **kw):
        raise InvalidArgument(message)

    monkeypatch.setattr(lifecycle, 'commit_v3_projection', rejected)
    recordings = {'r': {'v3_pending': True, 'claims': [{}, {}]}}
    existing = {'open': {'id': 'open', 'v3_unlocked': True}, 'closed': {'id': 'closed'}}
    planned = [
        {'id': 'new', 'v3_recording_ids': ['r']},
        {'id': 'open', 'v3_recording_ids': ['r', 'q']},
        {'id': 'closed', 'v3_recording_ids': ['r']},
    ]
    with pytest.raises(Conflict, match='^document_too_large$') as parked:
        service._commit('owner-id', 'token', recordings, existing, planned, [])
    assert parked.value.detail == expected
    logged = service.redacted_cause(parked.value)
    assert logged.endswith(expected) and logged.startswith('InvalidArgument limit=document bytes=')
    assert 'owner-id' not in logged and 'conversations/' not in logged
