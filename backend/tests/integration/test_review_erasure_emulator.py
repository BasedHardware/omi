"""Deleting a conversation erases what Review kept of it, on real Firestore transactions.

Each test writes through the real writers and then looks for the deleted words in every row of the owner.
"""

from datetime import datetime, timedelta, timezone
import json

import fakeredis
from google.cloud.firestore_v1.batch import WriteBatch
import pytest

from database import conversations, legal_holds, redis_db, users
from database import review_changes, review_erasure, review_store, review_transcript_changes
from database.review_changes import AgentEdit
from database.review_overlay_merge import transfer
from models.review import ChangeRef, ReviewAnswerV2, ReviewChange, ReviewItem, SpellingItem
from models.review_context import build_context
from tests.integration.test_card_delete_atomic_firestore import _busy, _delete, _hold
from tests.integration.test_conversation_batch_purge_emulator import _drain_erasures, plane, route  # noqa: F401
from utils import review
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
    erase = review_erasure.erase_review

    def ask_meanwhile(*args, **kwargs):
        monkeypatch.setattr(review_erasure, 'erase_review', erase)
        erase(*args, **kwargs)
        item = _question('gone').model_copy(update={'item_id': 'spelling:late'})
        review_store.enqueue_review_proposal(plane.uid, item, source=imported, evidence_version='v1')

    monkeypatch.setattr(review_erasure, 'erase_review', ask_meanwhile)
    result = conversations.delete_imported_limitless_conversations(plane.uid, firestore_client=plane.client)
    assert result['batch_deleted_ids'] == ['gone']
    assert _where(plane) == set()
    assert set(_changes(plane)) == {'title-kept', 'task'}


def test_an_import_delete_that_stops_half_way_leaves_no_history(monkeypatch, plane, imported):
    commit = WriteBatch.commit

    def lost(batch, *args, **kwargs):
        commit(batch, *args, **kwargs)
        raise RuntimeError('stopped here')

    monkeypatch.setattr(WriteBatch, 'commit', lost)
    with pytest.raises(RuntimeError):
        conversations.delete_imported_limitless_conversations(plane.uid, firestore_client=plane.client)
    assert not _rows(plane, 'conversations').document('gone').get().exists
    assert _where(plane) == set()


def test_a_quote_written_while_the_card_is_being_deleted_goes_too(monkeypatch, plane):
    erase, source = review_erasure.erase_quotes, _source(plane, 'gone')

    def late(*args, **kwargs):
        monkeypatch.setattr(review_erasure, 'erase_quotes', erase)
        erase(*args, **kwargs)
        _edit_task(plane, 'gone', named=False, source=source)

    monkeypatch.setattr(review_erasure, 'erase_quotes', late)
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


def test_a_held_account_keeps_everything_until_its_release(monkeypatch, plane, route):
    _edit_title(plane, 'gone')
    _edit_line(plane, 'gone')
    _ask(plane)
    _offer(plane)
    names = ('review_changes', 'review_proposals', 'review_answers')
    before = [_raw(plane, name) for name in names]
    _hold(plane)
    assert _delete(route).headers['X-Omi-Delete-Outcome'] == 'held_deferred'
    assert set(_drain_erasures(monkeypatch, route, passes=2)) == {'held'}
    assert [_raw(plane, name) for name in names] == before

    _hold(plane, active=False)
    assert 'erased' in _drain_erasures(monkeypatch, route)
    assert _where(plane) == set()


@pytest.mark.parametrize('step', ['erase_quotes', 'erase_review'])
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
    assert _where(plane) == set()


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


def test_a_merge_under_a_hold_keeps_the_history_of_its_sources(plane):
    _edit_title(plane, 'gone')
    _ask(plane)
    before = _raw(plane, 'review_changes'), _raw(plane, 'review_proposals')
    _hold(plane)
    _merge(plane)
    assert (_raw(plane, 'review_changes'), _raw(plane, 'review_proposals')) == before


def test_a_hold_that_cannot_be_read_stops_the_delete_before_the_card_goes(monkeypatch, plane):
    _edit_task(plane, 'gone', named=True)

    def unreadable(_uid):
        raise legal_holds.LegalHoldAuthorityUnavailable('synthetic')

    monkeypatch.setattr(review_erasure, 'assert_account_deletion_permitted', unreadable)
    with pytest.raises(legal_holds.LegalHoldAuthorityUnavailable):
        conversations.delete_conversation(plane.uid, 'gone')
    assert _rows(plane, 'conversations').document('gone').get().exists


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
    users.delete_user_data(plane.uid)
    assert list(plane.client.collection('users').document(plane.uid).collections()) == []
