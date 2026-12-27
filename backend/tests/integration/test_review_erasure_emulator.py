"""Deleting a conversation erases what Review kept of it, on real Firestore transactions.

Each test writes through the real writers and then looks for the deleted words in every row of the owner.
"""

import asyncio
from datetime import datetime, timedelta, timezone
import json
from unittest.mock import MagicMock

import fakeredis
from google.api_core.exceptions import Aborted, DeadlineExceeded
from google.cloud.firestore_v1.batch import WriteBatch
import pytest

from database import _client as database_client
from database import conversations, legal_holds, redis_db, users
from database import review_changes, review_erasure, review_store, review_transcript_changes
from database.go_conversation_purge import GO_SESSION_BINDING
from database.review_changes import AgentEdit
from database.review_overlay_merge import transfer
from models.review import (
    AgentProposalItem,
    ChangeRef,
    ReviewAnswerV2,
    ReviewChange,
    ReviewEvidence,
    ReviewItem,
    ReviewItemV2,
    SpeakerItem,
    SpellingItem,
    TaskItem,
)
from models.review_context import build_context
from routers import imports
from tests.integration.test_card_delete_atomic_firestore import _busy, _delete, _hold
from tests.integration.test_conversation_batch_purge_emulator import _drain_erasures, plane, route  # noqa: F401
from utils import review
from utils.conversations import typesense_index
from utils.other import local_storage, storage

pytestmark = pytest.mark.integration

NOW = datetime.now(timezone.utc)
SAID = 'The violet submarine leaves tonight.'
WORD = 'violet submarine'


@pytest.fixture(autouse=True)
def cards(monkeypatch, plane):
    """The card that is deleted, and one that is not."""
    monkeypatch.setenv('REVIEW_SURFACE_MODE', 'on')
    _card(plane, 'gone', SAID, minutes=0)
    _card(plane, 'kept', 'A quiet garden plan.', minutes=5)


def _rows(plane, collection):
    return plane.client.collection('users').document(plane.uid).collection(collection)


def _card(plane, cid, text, *, minutes):
    row = {
        'id': cid,
        'status': 'completed',
        'created_at': NOW,
        'started_at': NOW - timedelta(minutes=60 - minutes),
        'structured': {'title': f'About: {text}', 'overview': ''},
        'transcript_segments': [{'id': 's1', 'start': 0, 'end': 4, 'text': text, 'is_user': True}],
    }
    _rows(plane, 'conversations').document(cid).set(
        conversations.encode_conversation_for_write(plane.uid, row, 'standard')
    )


def _change(change_id, **fields):
    return ReviewChange(change_id=change_id, kind='other', title='Synthetic change', created_at=NOW, **fields)


def _edit_title(plane, cid):
    ref = ChangeRef(type='conversation', id=cid, label=SAID if cid == 'gone' else 'Garden')
    review_changes.record_agent_change(
        plane.uid,
        _change(f'title-{cid}', refs=[ref]),
        [AgentEdit(collection='conversations', document_id=cid, patch={'structured.title': 'A new title'})],
        edit_key=f'title-{cid}',
    )


def _edit_line(plane, cid):
    assert (
        review_transcript_changes.edit_user_segment(
            plane.uid, cid, 's1', f'Corrected in {cid}.', firestore_client=plane.client
        )
        == 'ok'
    )


def _question(cid):
    return ReviewItem(
        item_id='spelling:synthetic',
        kind='spelling',
        title='Which spelling?',
        created_at=NOW,
        source_ref=f'conversations/{cid}#s1',
        quote=WORD,
        spelling=SpellingItem(term_id='1', options=['Violet', 'Violett'], allow_custom=True),
    )


def _source(plane, cid):
    return {'records': {f'conversations/{cid}': conversations.get_conversation(plane.uid, cid)}}


def _edit_task(plane, cid, *, named, source=None):
    """An edit of a task, shown with the speech it came from. Only some of these name that conversation."""
    _rows(plane, 'action_items').document('task').set(
        {'id': 'task', 'description': 'Pack', 'status': 'active', 'completed': False}
    )
    ref = ChangeRef(type='conversation', id=cid, label=SAID)
    review_changes.record_agent_change(
        plane.uid,
        _change(
            'task',
            reason=f'You said: {SAID}',
            snippet=SAID,
            context=build_context(_question(cid), source or _source(plane, cid)),
            refs=[ref] if named else [],
        ),
        [AgentEdit(collection='action_items', document_id='task', patch={'status': 'completed', 'completed': True})],
        edit_key='task',
    )


def _ask(plane, cid='gone'):
    return review_store.enqueue_review_proposal(
        plane.uid, _question(cid), source=_source(plane, cid), evidence_version='v1'
    )


def _offer(plane):
    row = review_store.list_proposals(plane.uid)[0]
    item = ReviewItem.model_validate(row['item'])
    assert review_store.offer_item(plane.uid, item, row['source'], row['evidence_version'])


def _owed(plane):
    return [row.to_dict() for row in plane.client.collection(review_erasure.JOBS).stream()]


def _later(monkeypatch, **after):
    """The reconciler's pass at a time when what a delete left behind is due."""
    now = review_erasure._now() + timedelta(**after)
    monkeypatch.setattr(review_erasure, '_now', lambda: now)
    monkeypatch.setattr(database_client, 'get_firestore_client', review_store.client)
    return review_erasure.reconcile()


def _around(monkeypatch, name, before=None, after=None, module=review_erasure):
    """The real step, with something else happening right before or right after it."""
    real = getattr(module, name)

    def step(*args, **kwargs):
        if before:
            before(*args)
        result = real(*args, **kwargs)
        if after:
            after(*args)
        return result

    monkeypatch.setattr(module, name, step)


def _raw(plane, collection):
    return {row.id: row.to_dict() for row in _rows(plane, collection).stream()}


def _where(plane, word=WORD):
    """Every collection of the owner that still holds the word, readable or decrypted."""
    found = set()

    def look(owner):
        for collection in owner.collections():
            for row in collection.stream():
                text = json.dumps(review_store.decode_doc(plane.uid, row.to_dict()), default=str)
                if word in text:
                    found.add(collection.id)
                look(row.reference)

    look(plane.client.collection('users').document(plane.uid))
    return found


def _changes(plane):
    return {
        row['change']['change_id']: row
        for row in (review_store.require_doc(plane.uid, raw) for raw in _raw(plane, 'review_changes').values())
    }


@pytest.mark.parametrize('accepted', [False, True])
def test_a_deleted_card_takes_its_edits_and_leaves_those_of_another_card(monkeypatch, plane, route, accepted):
    for cid in ('gone', 'kept'):
        _edit_title(plane, cid)
        _edit_line(plane, cid)
    kept = {key: row for key, row in _raw(plane, 'review_changes').items() if 'kept' in _about(plane, row)}
    assert len(kept) == 2 and WORD in json.dumps(_changes(plane), default=str)

    if accepted:
        before = _raw(plane, 'review_changes')
        _busy(monkeypatch, route)
        assert _delete(route).headers['X-Omi-Delete-Outcome'] == 'accepted_deferred'
        assert _raw(plane, 'review_changes') == before  # Nothing goes before the delete is carried out.
        assert 'erased' in _drain_erasures(monkeypatch, route)
    else:
        assert _delete(route).status_code == 204

    assert _raw(plane, 'review_changes') == kept
    assert _where(plane) == set()
    review_changes.set_undone(plane.uid, 'title-kept', True)
    assert conversations.get_conversation(plane.uid, 'kept')['structured']['title'] == 'About: A quiet garden plan.'


def _about(plane, raw):
    row = review_store.require_doc(plane.uid, raw)
    return {
        (row.get('transcript_overlay') or {}).get('conversation_id'),
        *(e['document_id'] for e in row.get('edits', [])),
    }


@pytest.mark.parametrize('named', [True, False])
def test_an_edit_of_something_else_loses_only_the_quote(plane, route, named):
    _edit_task(plane, 'gone', named=named)
    before = _changes(plane)['task']
    assert _delete(route).status_code == 204

    assert _where(plane) == set()
    after = _changes(plane)['task']
    assert after['edits'] == before['edits']
    assert [ref['id'] for ref in after['change']['refs']] == (['gone'] if named else [])
    review_changes.set_undone(plane.uid, 'task', True)
    assert _rows(plane, 'action_items').document('task').get().to_dict()['status'] == 'active'


def test_a_card_marked_as_a_repeat_of_a_deleted_one_can_still_be_brought_back(plane, route):
    refs = [
        ChangeRef(type='conversation', id='kept', label='Garden'),
        ChangeRef(type='conversation', id='gone', label=SAID),
    ]
    review_changes.record_agent_change(
        plane.uid,
        _change('repeat', edit_kind='merge_conversations', before='Garden', after=SAID, refs=refs),
        [
            AgentEdit(
                collection='conversations',
                document_id='kept',
                patch={'dream_duplicate_of': 'gone', 'dream_duplicate': True},
            )
        ],
        edit_key='repeat',
    )
    assert _delete(route).status_code == 204
    assert _where(plane) == set()
    assert _changes(plane)['repeat']['change']['before'] == 'Garden'
    review_changes.set_undone(plane.uid, 'repeat', True)
    assert not _rows(plane, 'conversations').document('kept').get().to_dict().get('dream_duplicate_of')


@pytest.fixture
def imported(plane):
    """Only a card without stored words is deleted in a batch."""
    for cid in ('gone', 'kept'):
        _edit_title(plane, cid)
    _edit_task(plane, 'gone', named=False)
    _ask(plane)
    _offer(plane)
    source = _source(plane, 'gone')
    patch = {'imported': True, 'source': 'limitless', 'transcript_segments': []}
    _rows(plane, 'conversations').document('gone').update(patch)
    return source


def test_deleting_imported_cards_takes_their_history_too(monkeypatch, plane, imported):
    def ask_meanwhile(*_args):
        item = _question('gone').model_copy(update={'item_id': 'spelling:late'})
        review_store.enqueue_review_proposal(plane.uid, item, source=imported, evidence_version='v1')

    _around(monkeypatch, 'job', before=ask_meanwhile)
    result = conversations.delete_imported_limitless_conversations(plane.uid, firestore_client=plane.client)
    assert result['batch_deleted_ids'] == ['gone']
    assert _where(plane) == set() and _owed(plane) == []
    assert len(_raw(plane, 'review_proposals')) == 2
    assert set(_changes(plane)) == {'title-kept', 'task'}


def test_an_import_delete_that_stops_after_its_commit_is_finished(monkeypatch, plane, imported):
    commit = WriteBatch.commit

    def lost(batch, *args, **kwargs):
        commit(batch, *args, **kwargs)
        raise RuntimeError('stopped here')

    with monkeypatch.context() as stopped:
        stopped.setattr(WriteBatch, 'commit', lost)
        with pytest.raises(RuntimeError):
            conversations.delete_imported_limitless_conversations(plane.uid, firestore_client=plane.client)
    assert not _rows(plane, 'conversations').document('gone').get().exists
    # A retry finds no card, so it is the owed row that still knows it.
    result = conversations.delete_imported_limitless_conversations(plane.uid, firestore_client=plane.client)
    assert result['deleted_count'] == 0 and _where(plane)

    assert _later(monkeypatch, minutes=29) == 0 and _where(plane)
    assert _later(monkeypatch, minutes=2) == 1
    assert _where(plane) == set() and _owed(plane) == []
    assert set(_changes(plane)) == {'title-kept', 'task'}


def test_each_batch_of_imported_cards_owes_its_own(plane, monkeypatch):
    for cid in ('gone', 'kept'):
        _edit_title(plane, cid)
        patch = {'imported': True, 'source': 'limitless', 'transcript_segments': []}
        _rows(plane, 'conversations').document(cid).update(patch)
    owed = []
    _around(monkeypatch, 'erase_review', before=lambda *_args: owed.extend(_owed(plane)))
    conversations.delete_imported_limitless_conversations(plane.uid, firestore_client=plane.client, batch_size=1)
    assert sorted([known['id'] for known in row['conversations']] for row in owed) == [['gone'], ['kept']]
    assert _raw(plane, 'review_changes') == {} and _owed(plane) == []


def test_a_quote_written_while_the_card_is_being_deleted_goes_too(monkeypatch, plane):
    source = _source(plane, 'gone')
    _around(monkeypatch, 'owe', before=lambda *_args: _edit_task(plane, 'gone', named=False, source=source))
    conversations.delete_conversation(plane.uid, 'gone')
    assert _where(plane) == set()
    assert set(_changes(plane)) == {'task'}


def test_a_quote_of_another_card_stays(plane, route):
    _edit_task(plane, 'kept', named=False)
    before = _raw(plane, 'review_changes')
    assert _delete(route).status_code == 204
    assert _raw(plane, 'review_changes') == before


def test_a_question_closes_without_its_text_and_is_not_asked_again(plane, route):
    _ask(plane)
    _offer(plane)
    assert {'review_proposals', 'review_answers'} <= _where(plane)
    assert _delete(route).status_code == 204

    assert _where(plane) == set()
    (row,) = _raw(plane, 'review_proposals').values()
    assert row['status'] == 'resolved' and row['resolution'] == 'source_deleted'
    assert _raw(plane, 'review_answers') == {}
    assert review_store.list_proposals(plane.uid) == []


def test_a_given_answer_keeps_its_receipt(plane, route):
    _ask(plane)
    _offer(plane)
    answer = ReviewAnswerV2(not_sure=True)
    receipt = review.answer_item(plane.uid, 'spelling:synthetic', answer)
    assert _delete(route).status_code == 204

    assert _where(plane) == set()
    assert review.answer_item(plane.uid, 'spelling:synthetic', answer) == receipt


@pytest.mark.parametrize('erased', [True, False])
@pytest.mark.parametrize('asked_about', ['gone', 'kept'])
def test_no_question_is_stored_with_a_deleted_card(monkeypatch, plane, route, erased, asked_about):
    source = {'records': {**_source(plane, 'gone')['records'], **_source(plane, 'kept')['records']}}
    if not erased:
        _busy(monkeypatch, route)
    assert _delete(route).status_code == 204
    for records in (source, {'records': {}}) if asked_about == 'gone' else (source,):
        with pytest.raises(review_store.ReviewStale):
            review_store.enqueue_review_proposal(
                plane.uid, _question(asked_about), source=records, evidence_version='v1'
            )
    assert _raw(plane, 'review_proposals') == {}


def _speaker(cid):
    speaker = SpeakerItem(
        prompt_id='p',
        conversation_id=cid,
        conversation_title=SAID,
        start=0,
        end=4,
        candidates=[],
        affected_conversation_count=1,
        context=[],
    )
    return ReviewItem(item_id='speaker:p', kind='speaker', title='Who?', created_at=NOW, quote=SAID, speaker=speaker), {
        'conversation_id': cid
    }


def _task(cid):
    evidence = ReviewEvidence(quote=SAID, conversation_id=cid, conversation_title=SAID)
    task = TaskItem(candidate_id='t', description='Pack', evidence=evidence)
    # The candidate also names a card that is long gone. It holds none of its words.
    source = {
        'account_generation': 1,
        'proposed_action': 'create',
        'evidence_refs': [{'kind': 'conversation', 'id': 'merged-away'}, {'kind': 'conversation', 'id': cid}],
    }
    return ReviewItem(item_id='task:t', kind='task', title='Add?', created_at=NOW, quote=SAID, task=task), source


def _proposal(cid):
    edit = {'kind': 'title', 'target': f'conversations/{cid}', 'before': SAID, 'after': 'Trip', 'reason': 'Clearer'}
    edit['evidence'] = [f'conversations/{cid}#s1']
    proposal = AgentProposalItem.model_validate({'edit': edit, 'target_label': SAID})
    item = ReviewItemV2(
        item_id='agent_proposal:a', kind='agent_proposal', title='Title', created_at=NOW, agent_proposal=proposal
    )
    return item, {}


@pytest.mark.parametrize('question', [lambda cid: (_question(cid), {}), _speaker, _task, _proposal])
@pytest.mark.parametrize('how', ['erased', 'accepted', 'tombstoned', 'imported', 'redirected'])
def test_a_question_read_before_the_delete_is_not_offered_after_it(monkeypatch, plane, route, question, how):
    """Whoever lists the questions has read them by now, with their words."""
    (item, source), (other, other_source) = question('gone'), question('kept')
    if question is _task:
        _rows(plane, 'candidates').document('t').set({'status': 'pending', 'account_generation': 1})
    if how == 'accepted':
        _busy(monkeypatch, route)
    if how in {'erased', 'accepted'}:
        assert _delete(route).status_code == 204
    elif how == 'tombstoned':
        _rows(plane, 'deleted_conversations').document('gone').set({'deleted_at': NOW})
    elif how == 'redirected':
        _rows(plane, 'conversations').document('gone').set({'id': 'gone', 'deleted': True, 'sync_merged_into': 'kept'})
    else:
        _rows(plane, 'conversations').document('gone').delete()
    assert review_store.offer_item(plane.uid, item, source, 'v1') is False
    assert _raw(plane, 'review_answers') == {}
    assert review_store.offer_item(plane.uid, other, other_source, 'v1') is True


def test_a_question_that_was_closed_meanwhile_is_not_offered(plane):
    """It named the deleted card in a stored record only, which is no reason to refuse it by itself."""
    about = {'records': {'memory_items/m': {'content': SAID, 'evidence': [{'conversation_id': 'gone'}]}}}
    item = _question('kept')
    _rows(plane, 'memory_items').document('m').set({'status': 'active'})
    review_store.enqueue_review_proposal(plane.uid, item, source=about, evidence_version='v1')
    conversations.delete_conversation(plane.uid, 'gone')
    assert review_store.offer_item(plane.uid, item, about, 'v1') is False
    assert _where(plane) == set()


def test_a_question_about_a_merged_card_is_still_asked(plane):
    """Its record names the cards it was made of. They are gone, and rightly so."""
    record = {**_source(plane, 'kept')['records']['conversations/kept'], 'sync_merged_from': ['old']}
    record['audio_files'] = [{'conversation_id': 'old'}]
    source = {'records': {'conversations/kept': record}}
    review_store.enqueue_review_proposal(plane.uid, _question('kept'), source=source, evidence_version='v1')
    _offer(plane)


def test_a_question_is_not_stored_when_its_evidence_changed_meanwhile(plane):
    """A memory that goes together with its card takes its words with it."""
    memory = _rows(plane, 'memory_items').document('m')
    memory.set({'content': SAID})
    source = {'records': {'memory_items/m': {'content': SAID}}, 'fences': {'memory_items/m': {'content': SAID}}}
    memory.delete()
    with pytest.raises(review_store.ReviewConflict):
        review_store.enqueue_review_proposal(plane.uid, _question('kept'), source=source, evidence_version='v1')
    assert _where(plane) == {'conversations'}


def _history(plane):
    return [_raw(plane, name) for name in ('review_changes', 'review_proposals', 'review_answers')]


def test_a_held_account_keeps_everything_until_its_release(monkeypatch, plane, route):
    _edit_title(plane, 'gone')
    _edit_line(plane, 'gone')
    _ask(plane)
    _offer(plane)
    before = _history(plane)
    _hold(plane)
    assert _delete(route).headers['X-Omi-Delete-Outcome'] == 'held_deferred'
    assert set(_drain_erasures(monkeypatch, route, passes=2)) == {'held'}
    assert _history(plane) == before

    _hold(plane, active=False)
    assert 'erased' in _drain_erasures(monkeypatch, route)
    assert _where(plane) == set()


@pytest.mark.parametrize('step', ['owe', 'erase_review'])
def test_a_delete_that_fails_half_way_is_finished_by_the_runner(monkeypatch, plane, route, step):
    _edit_title(plane, 'gone')
    _edit_line(plane, 'gone')
    _edit_task(plane, 'gone', named=False)
    _ask(plane)
    _offer(plane)
    erase = getattr(review_erasure, step)

    def lost(*_args, **_kwargs):
        monkeypatch.setattr(review_erasure, step, erase)
        raise RuntimeError('stopped here')

    monkeypatch.setattr(review_erasure, step, lost)
    assert _delete(route).status_code == 500
    assert _where(plane)
    assert 'erased' in _drain_erasures(monkeypatch, route)
    assert _where(plane) == set() and _owed(plane) == []


def _break_review(monkeypatch, failure):
    """Review can't be read in time, a row can't be written, or nobody can say whether the account is on hold."""

    def fail(*_args, **_kwargs):
        raise error('synthetic')

    step, error = {
        'read': ('_found', DeadlineExceeded),
        'write': ('run_with_transaction_contention_retry', Aborted),
        'hold': ('assert_legal_hold_inactive_transaction', legal_holds.LegalHoldAuthorityUnavailable),
    }[failure]
    monkeypatch.setattr(review_erasure, step, fail)
    return f'event=review_erasure outcome=owed error_type={error.__name__}'


FAILURES = ['read', 'write', 'hold']


@pytest.mark.parametrize('cascade', [False, True])
@pytest.mark.parametrize('failure', FAILURES)
def test_a_failure_in_review_leaves_nothing_else_of_the_card(monkeypatch, plane, route, caplog, failure, cascade):
    """A repeated delete is answered at once, so what this one skips nobody would erase."""
    _edit_title(plane, 'gone')
    _edit_task(plane, 'gone', named=False)
    _ask(plane)
    _offer(plane)
    offer = {'source_kind': 'conversation', 'source_id': 'gone', 'content': SAID, 'state': 'ready'}
    _rows(plane, 'proactivity_items').document('offer').set(offer)
    late = _rows(plane, 'conversations').document('gone').collection('late').document('row')

    def written_meanwhile(*_args):
        late.set({'text': SAID})

    _around(monkeypatch, 'delete_pipeline_ledger_row', after=written_meanwhile, module=conversations)
    index = MagicMock()
    monkeypatch.setattr(typesense_index, 'delete_conversation_index_doc', index)

    with monkeypatch.context() as outage:
        logged = _break_review(outage, failure)
        assert _delete(route, cascade=cascade).status_code == 204
    assert logged in caplog.text
    index.assert_called_once_with(plane.uid, 'gone')
    assert not late.get().exists
    assert _where(plane) == {'review_changes', 'review_proposals', 'review_answers'} and len(_owed(plane)) == 1

    assert _later(monkeypatch, minutes=31) == 1
    assert _where(plane) == set() and _owed(plane) == []


@pytest.mark.parametrize('failure', FAILURES)
def test_a_failure_in_review_still_cleans_up_after_an_import_delete(monkeypatch, plane, imported, caplog, failure):
    vectors, index = MagicMock(), MagicMock()
    monkeypatch.setattr(imports, 'vector_db', vectors)
    monkeypatch.setattr(imports, 'delete_conversation_index_doc', index)
    folder = _rows(plane, 'folders').document('trip')
    folder.set({'conversation_count': 1})
    _rows(plane, 'conversations').document('gone').update({'folder_id': 'trip'})

    with monkeypatch.context() as outage:
        logged = _break_review(outage, failure)
        result = asyncio.run(imports.delete_limitless_conversations(uid=plane.uid))
    assert result['deleted_count'] == 1 and logged in caplog.text
    assert folder.get().to_dict()['conversation_count'] == 0
    vectors.delete_conversation_vectors_batch.assert_called_once_with(plane.uid, ['gone'])
    index.assert_called_once_with(plane.uid, 'gone')
    assert _where(plane) and len(_owed(plane)) == 1

    assert _later(monkeypatch, minutes=31) == 1
    assert _where(plane) == set() and _owed(plane) == []


def _merge(plane, **options):
    _card(plane, 'merged', SAID, minutes=0)
    assert transfer(plane.uid, ['gone'], 'merged', firestore_client=plane.client)
    conversations.delete_conversation(plane.uid, 'gone', merged_into='merged', **options)


def test_a_merge_moves_a_correction_and_the_merged_card_takes_it(plane, route):
    _edit_title(plane, 'gone')
    _edit_line(plane, 'gone')
    _merge(plane)
    (moved,) = _changes(plane).values()
    assert moved['transcript_overlay']['conversation_id'] == 'merged'
    assert moved['change']['context']['segments']  # It still shows where in the recording it was made.
    assert conversations.get_conversation(plane.uid, 'merged')['transcript_segments'][0]['text'] == 'Corrected in gone.'
    review_changes.set_undone(plane.uid, moved['change']['change_id'], True)
    assert conversations.get_conversation(plane.uid, 'merged')['transcript_segments'][0]['text'] == SAID

    assert _delete(route, 'merged').status_code == 204
    assert _raw(plane, 'review_changes') == {}
    assert _where(plane) == set()


@pytest.mark.parametrize('redirect', [False, True])
def test_a_merge_under_a_hold_keeps_the_history_of_its_sources_until_the_release(monkeypatch, plane, redirect):
    """No delete of the owner covers a merged card, so nobody else would come back for it."""
    if redirect:
        _rows(plane, 'conversations').document('gone').update({GO_SESSION_BINDING: 'synthetic'})
    _edit_title(plane, 'gone')
    _edit_task(plane, 'gone', named=False)
    _ask(plane)
    before = _history(plane)
    _hold(plane)
    _merge(plane)
    assert _rows(plane, 'conversations').document('gone').get().exists == redirect
    assert _history(plane) == before
    assert _later(monkeypatch, minutes=31) == 0
    assert _history(plane) == before

    _hold(plane, active=False)
    assert _later(monkeypatch, minutes=59) == 0 and _history(plane) == before
    assert _later(monkeypatch, minutes=2) == 1
    assert _owed(plane) == [] and _where(plane) == {'conversations'}  # The merged card has these words now.
    assert set(_changes(plane)) == {'task'}


def test_the_history_of_the_merged_card_outlives_a_late_erasure_of_its_source(monkeypatch, plane):
    """Both start at the same moment, and a quote does not always say which of them it is from."""
    _hold(plane)
    _merge(plane)
    _edit_task(plane, 'merged', named=False)
    row = _rows(plane, 'review_changes').document(review_store.safe_id('task'))
    row.update({'created_at': NOW + timedelta(days=1)})
    _hold(plane, active=False)
    quoted = _raw(plane, 'review_changes')
    _rows(plane, 'review_proposals').document('about-gone').set(
        review_store.encode_doc(plane.uid, {'item': {}, 'source': _source_of('gone'), 'status': 'pending'})
    )
    plane.client.collection(review_erasure.JOBS).document('late').set(
        review_erasure.job(plane.uid, {'gone': NOW - timedelta(minutes=60)}, plane.client)[1]
    )
    assert _later(monkeypatch, days=2) == 1
    assert _raw(plane, 'review_changes') == quoted
    assert _raw(plane, 'review_proposals')['about-gone']['resolution'] == 'source_deleted'


def _source_of(cid):
    return {'records': {f'conversations/{cid}': {'text': SAID}}}


@pytest.mark.parametrize('read', ['review_changes', 'review_proposals', 'review_answers'])
def test_a_hold_that_lands_during_the_erasure_stops_it(monkeypatch, plane, read):
    """A merge does not take the account gate, so a hold can be placed between the reading and the writing."""
    _edit_title(plane, 'gone')
    _ask(plane)
    _offer(plane)

    def held_meanwhile(_uid, collection, *_args):
        if collection == read:
            _hold(plane)

    before = _raw(plane, read)
    with monkeypatch.context() as reading:
        _around(reading, '_found', after=held_meanwhile)
        conversations.delete_conversation(plane.uid, 'gone')
    assert before and _raw(plane, read) == before
    (job,) = _owed(plane)
    assert [known['id'] for known in job['conversations']] == ['gone']

    _hold(plane, active=False)
    assert _later(monkeypatch, minutes=31) == 1
    assert _where(plane) == set() and _owed(plane) == []


def test_a_hold_that_cannot_be_read_erases_nothing_and_leaves_it_owed(monkeypatch, plane):
    _edit_task(plane, 'gone', named=True)
    before = _history(plane)

    def unreadable(*_args, **_kwargs):
        raise legal_holds.LegalHoldAuthorityUnavailable('synthetic')

    with monkeypatch.context() as outage:
        outage.setattr(review_erasure, 'assert_legal_hold_inactive_transaction', unreadable)
        conversations.delete_conversation(plane.uid, 'gone')
        assert _later(monkeypatch, minutes=31) == 0
    assert _history(plane) == before and len(_owed(plane)) == 1
    assert _later(monkeypatch, minutes=31) == 1
    assert _where(plane) == set() and _owed(plane) == []


def test_a_repeated_delete_still_knows_when_the_card_started(monkeypatch, plane):
    """The quote names no card, and the card with its time is gone."""
    _edit_task(plane, 'gone', named=False)
    erase = review_erasure._erase
    with monkeypatch.context() as stopped:
        stopped.setattr(review_erasure, '_erase', lambda *a, **k: 1 / 0)
        conversations.delete_conversation(plane.uid, 'gone')
    assert review_erasure._erase is erase and _where(plane) == {'review_changes'}
    conversations.delete_conversation(plane.uid, 'gone')
    assert _where(plane) == set() and _owed(plane) == []


def test_a_delete_that_was_refused_leaves_the_history_of_a_living_card(monkeypatch, plane):
    _edit_title(plane, 'gone')
    before = _history(plane)
    with monkeypatch.context() as refused:
        refused.setattr(conversations, 'bump_conversation_epoch', lambda *a, **k: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            conversations.delete_conversation(plane.uid, 'gone')
    assert len(_owed(plane)) == 1
    assert _later(monkeypatch, minutes=31) == 1
    assert _history(plane) == before and _owed(plane) == []


def test_one_erasure_that_fails_does_not_stop_the_others(monkeypatch, plane, caplog):
    for cid in ('gone', 'kept'):
        _edit_title(plane, cid)
    with monkeypatch.context() as stopped:
        stopped.setattr(review_erasure, '_erase', lambda *a, **k: 1 / 0)
        for cid in ('gone', 'kept'):
            conversations.delete_conversation(plane.uid, cid)
    erase = review_erasure._erase

    def one_fails(uid, spoken, *args):
        if 'gone' in spoken:
            raise TypeError('synthetic')
        erase(uid, spoken, *args)

    monkeypatch.setattr(review_erasure, '_erase', one_fails)
    assert _later(monkeypatch, minutes=31) == 1
    assert set(_changes(plane)) == {'title-gone'}
    (job,) = _owed(plane)
    assert [known['id'] for known in job['conversations']] == ['gone']
    assert 'outcome=failed error_type=TypeError' in caplog.text
    assert _later(monkeypatch, minutes=1) == 0  # It waits before the next try.
    monkeypatch.setattr(review_erasure, '_erase', erase)
    assert _later(monkeypatch, minutes=31) == 1 and _raw(plane, 'review_changes') == {}


def test_a_delete_repeated_during_the_reconciliation_still_owes(monkeypatch, plane):
    job, row = review_erasure.job(plane.uid, {'gone': None}, plane.client)
    job.set(row)
    _rows(plane, 'conversations').document('gone').delete()

    def repeated(*_args):
        review_erasure.owe(plane.uid, 'gone', None, firestore_client=plane.client)

    _around(monkeypatch, '_erase', after=repeated)
    assert _later(monkeypatch, minutes=31) == 0
    assert len(_owed(plane)) == 1


def test_a_mistake_in_the_choice_of_rows_is_not_taken_for_an_unreadable_row(monkeypatch, plane, caplog):
    _edit_title(plane, 'gone')
    with monkeypatch.context() as wrong:
        wrong.setattr(review_erasure, '_is_about', lambda *a: len(None))
        conversations.delete_conversation(plane.uid, 'gone')
    assert len(_owed(plane)) == 1
    assert 'outcome=owed error_type=TypeError' in caplog.text and 'unreadable' not in caplog.text


def test_a_row_nobody_can_read_does_not_stop_the_delete(plane, route, caplog):
    _edit_title(plane, 'gone')
    _rows(plane, 'review_changes').document('broken').set({'change': {'review_encrypted_v1': 'not a cipher'}})
    assert _delete(route).status_code == 204
    assert set(_raw(plane, 'review_changes')) == {'broken'}
    assert 'event=review_erasure outcome=unreadable collection=review_changes count=1' in caplog.text


def test_a_card_without_review_rows_deletes_as_before(plane, route):
    assert _delete(route).status_code == 204
    assert _where(plane) == set()
    assert not _rows(plane, 'conversations').document('gone').get().exists


def test_deleting_the_account_leaves_no_history_at_all(plane, monkeypatch, tmp_path):
    monkeypatch.setattr(redis_db, 'r', fakeredis.FakeRedis())
    # A real storage client looks for a login on the network.
    bucket = local_storage.LocalStorageClient(tmp_path).bucket('demo-private')
    monkeypatch.setattr(storage, 'get_private_cloud_sync_bucket', lambda: bucket)
    for cid in ('gone', 'kept'):
        _edit_title(plane, cid)
    _edit_line(plane, 'gone')
    _edit_task(plane, 'gone', named=False)
    _ask(plane)
    _offer(plane)
    job, row = review_erasure.job(plane.uid, {'gone': NOW}, plane.client)
    job.set(row)
    users.delete_user_data(plane.uid)
    assert _owed(plane) == []
    assert list(plane.client.collection('users').document(plane.uid).collections()) == []
