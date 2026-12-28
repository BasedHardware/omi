"""A deleted card makes the Go sessions behind it owe one more save, on the Firestore emulator.

The delete, its obligation, the dispatcher and the runner are the real ones. workerd is a list of what it was asked. Run as
``test_conversation_batch_purge_emulator.py`` says.
"""

import json

from google.cloud import firestore
import pytest

from database import conversation_tombstones, legal_holds
from database import session_audio_purge_jobs as jobs
from tests.integration.test_card_delete_atomic_firestore import (  # noqa: F401  (pytest fixture)
    _at,
    _busy,
    _card,
    _claim,
    _delete,
    _rows,
    cards,
)
from tests.integration.test_conversation_batch_purge_emulator import _drain_erasures, plane, route  # noqa: F401
from tests.integration.test_session_audio_purge_emulator import (  # noqa: F401  (pytest fixture)
    _deliver,
    _due,
    _merging,
    _owed,
    _owed_rows,
    _pass,
    _purge_world,
    _the_owed_row,
    bucket,
    merge,
    sent,
)
from tests.support.purge_dispatch import purge_tasks  # noqa: F401  (pytest fixture)
from utils import cloud_tasks
from utils.batch_pipeline import go_session, go_session_audio
from utils.batch_pipeline.go_transport import GoAdmissionUnavailable
from utils.conversations import deletion_batch_purge
from utils.conversations.v3 import service

pytestmark = pytest.mark.integration

TRANSPORT = go_session._call


class _Workerd:
    def __init__(self):
        self.asked, self.reply = [], {'version': 1}

    def __call__(self, method, path, uid, body, **_options):
        assert (method, path) == ('POST', '/internal/batch/session-audio-cut')
        self.asked.append((uid, json.loads(body)['conversations']))
        return self.reply


@pytest.fixture
def workerd(monkeypatch):
    monkeypatch.setenv('GO_BATCH_WORKERD_URL', 'https://workerd.example')
    workerd = _Workerd()
    monkeypatch.setattr(go_session, '_call', workerd)
    return workerd


@pytest.fixture
def real_call(monkeypatch, world):
    """The transport itself, with everything it needs but the address."""
    monkeypatch.setattr(go_session, '_call', TRANSPORT)
    monkeypatch.setenv('GO_BATCH_WORKERD_AUDIENCE', 'https://workerd.example')
    monkeypatch.setenv('GO_BATCH_SESSION_EDGE_KEY', 'k' * 32)


@pytest.fixture
def world(cards, route, bucket, sent, workerd):  # noqa: F811
    """The route, the account, the bucket, the queue and workerd of these tests. The last one is the fixture."""
    return workerd


def _record_deletion(plane, cid='gone', **options):
    with deletion_batch_purge.deferred_batch_purges(plane.uid):
        conversation_tombstones.record_deletion(plane.uid, cid, **options)


def _run(plane, job, erase=lambda *_: None):
    generation = int(_owed(plane, job).get().to_dict().get('generation') or 0)
    return jobs.run(job, generation, erase=erase, owe_saves=go_session_audio.owe_saves)


def _first_pass(plane, sent, job):
    _due(plane, job, age=jobs.PASSES[0])
    return _pass(sent)


@pytest.mark.parametrize('cascade', [True, False])
def test_the_first_later_pass_makes_the_recording_owe_a_save_once(cards, route, sent, world, cascade):
    _rows(cards).document('rec').update({'sync_merged_from': ['donor', 'bad/id'], 'sync_batch_session_id': 'go'})
    assert _delete(route, cascade=cascade).status_code == 204
    job, row = _the_owed_row(cards)
    assert row[jobs.CUT_RECORDINGS] == ['rec'] and _pass(sent) == [] == world.asked
    # A session keeps the conversation it recorded into, also after that was merged into the recording.
    assert '"erased"' in _first_pass(cards, sent, job)[0][1]
    assert world.asked == [(cards.uid, ['rec', 'donor'])]
    assert jobs.CUT_RECORDINGS not in _owed(cards, job).get().to_dict()
    _due(cards, job, age=jobs.PASSES[1])
    assert '"erased"' in _pass(sent)[0][1] and len(world.asked) == 1 and _owed_rows(cards) == []


@pytest.mark.parametrize('age', jobs.PASSES)
def test_the_debt_stays_until_workerd_has_it(cards, route, sent, world, age):
    assert _delete(route).status_code == 204
    job, _ = _the_owed_row(cards)
    for reply in (None, {}):  # A workerd without the route answers 404.
        world.reply = reply
        _due(cards, job, age=age)
        assert _pass(sent)[0][0] == 500 and _the_owed_row(cards)[1][jobs.CUT_RECORDINGS] == ['rec']
    world.reply = {'version': 1}
    assert _deliver(sent[0])[0] == 200 and world.asked == [(cards.uid, ['rec'])] * 3
    assert all(jobs.CUT_RECORDINGS not in row for row in _owed_rows(cards))


def test_an_accepted_delete_owes_it_once_the_runner_has_cut_the_recording(monkeypatch, cards, route, sent, world):
    with monkeypatch.context() as busy:
        _busy(busy, route)
        assert _delete(route).headers['X-Omi-Delete-Outcome'] == 'accepted_deferred'
        assert _owed_rows(cards) == []
        _drain_erasures(busy, route)
    job, row = _the_owed_row(cards)
    assert row[jobs.CUT_RECORDINGS] == ['rec']
    assert _run(cards, job) == 'erased' and world.asked == [(cards.uid, ['rec'])]


def test_each_of_several_deleted_cards_owes_it_for_all_its_recordings(cards, route, sent, world):
    _rows(cards).document('other').set({'id': 'other', 'recording': True, 'status': 'completed', 'claims': []})
    _rows(cards).document('kept').update({'recording_pieces': [{'recording_id': 'other'}]})
    for cid in ('gone', 'kept'):
        assert _delete(route, cid).status_code == 204
    owed = {row['conversation_ids'][0]: row[jobs.CUT_RECORDINGS] for row in _owed_rows(cards)}
    assert owed == {'gone': ['rec'], 'kept': ['other', 'rec']}


@pytest.mark.parametrize('recordings, merged', [(['rec', 'whole'], []), (['whole'], ['source'])])
def test_a_recording_erased_whole_leaves_the_row_that_covers_more(
    monkeypatch, cards, route, sent, world, recordings, merged
):
    _purge_world(cards, monkeypatch)
    monkeypatch.setattr(cloud_tasks, 'is_conversation_batch_purge_dispatch_configured', lambda: True)
    _rows(cards).document('whole').set(
        {'id': 'whole', 'recording': True, 'status': 'completed', 'claims': [_claim('gone', 0, 60)]}
    )
    _rows(cards).document('source').set({'id': 'source', 'deleted': True, 'sync_merged_into': 'gone'})
    _rows(cards).document('gone').set({**_card('gone', 0, 60, *recordings), 'sync_merged_from': merged})
    assert _delete(route).status_code == 204
    service.purge_audio(cards.uid, 'whole')
    owed = {row['conversation_ids'][-1]: row for row in _owed_rows(cards)}
    assert owed.keys() == {'gone', 'whole'} and jobs.CUT_RECORDINGS not in owed['whole']
    assert owed['gone']['conversation_ids'] == [*merged, 'gone']
    assert owed['gone'][jobs.CUT_RECORDINGS] == recordings


def test_a_hold_keeps_the_debt_and_nothing_is_asked(cards, route, sent, world):
    assert _delete(route).status_code == 204
    job, _ = _the_owed_row(cards)
    legal_holds.place_legal_hold(cards.uid, issuer='legal_hold_service')
    assert '"held"' in _first_pass(cards, sent, job)[0][1] and world.asked == []
    legal_holds.place_legal_hold(cards.uid, issuer='legal_hold_service', active=False)
    assert '"erased"' in _first_pass(cards, sent, job)[0][1] and world.asked == [(cards.uid, ['rec'])]


def test_a_repeated_delete_adds_what_is_missing_and_keeps_the_clocks(cards, sent, world):
    _record_deletion(cards)
    owed = _the_owed_row(cards)
    _record_deletion(cards)
    assert _the_owed_row(cards) == owed
    _owed(cards, owed[0]).update({jobs.CUT_RECORDINGS: firestore.DELETE_FIELD})  # A merge owed the row before.
    _record_deletion(cards)
    assert _the_owed_row(cards) == owed


def test_a_delete_during_the_last_pass_is_not_lost(cards, sent, world):
    _record_deletion(cards)
    job, _ = _the_owed_row(cards)
    _owed(cards, job).update({jobs.CUT_RECORDINGS: firestore.DELETE_FIELD})
    _due(cards, job, age=jobs.PASSES[-1])
    assert _run(cards, job, erase=lambda *_: _record_deletion(cards)) == 'superseded'
    assert world.asked == [] and _the_owed_row(cards)[1][jobs.CUT_RECORDINGS] == ['rec']
    assert _run(cards, job) == 'erased' and world.asked == [(cards.uid, ['rec'])] and _owed_rows(cards) == []


def test_a_merge_deletes_nothing_from_a_recording(plane, bucket, sent, merge, workerd):  # noqa: F811
    _merging(plane, bucket, v3_derived=True, v3_recording_ids=['rec'])
    merge.delete_merged_source(plane.uid, 'conversation', 'merged')
    job, row = _the_owed_row(plane)
    assert jobs.CUT_RECORDINGS not in row
    assert _first_pass(plane, sent, job)[0][0] == 200 and workerd.asked == []


@pytest.mark.parametrize(
    'row, options',
    [
        ({'v3_claims_transferred_to': 'other'}, {}),  # Another card shows its time now.
        ({}, {'kept_by_merge': True}),
    ],
)
def test_a_card_whose_sound_nobody_deleted_owes_nothing(cards, sent, world, row, options):
    _rows(cards).document('gone').set(row, merge=True)
    _record_deletion(cards, **options)
    assert jobs.CUT_RECORDINGS not in _the_owed_row(cards)[1]


def test_a_deployment_without_workerd_has_nobody_to_ask(monkeypatch, cards, route, sent, world):
    monkeypatch.delenv('GO_BATCH_WORKERD_URL')
    monkeypatch.delenv('OMI_ENV_STAGE', raising=False)
    assert _delete(route).status_code == 204
    assert _first_pass(cards, sent, _the_owed_row(cards)[0])[0][0] == 200 and world.asked == []


@pytest.mark.parametrize('age', jobs.PASSES)
@pytest.mark.parametrize('address', [None, '', ' '])
def test_production_without_the_address_of_workerd_is_an_error(
    monkeypatch, cards, route, sent, real_call, address, age
):
    assert _delete(route).status_code == 204
    job, _ = _the_owed_row(cards)
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    if address is None:
        monkeypatch.delenv('GO_BATCH_WORKERD_URL')
    else:
        monkeypatch.setenv('GO_BATCH_WORKERD_URL', address)
    _due(cards, job, age=age)
    assert _pass(sent)[0][0] == 500 and _the_owed_row(cards)[1][jobs.CUT_RECORDINGS] == ['rec']


def test_workerd_refusals_are_not_an_answer(world):
    world.reply = None
    with pytest.raises(GoAdmissionUnavailable):
        go_session_audio.owe_saves('u', ['rec'])
    go_session_audio.owe_saves('u', ['bad/id'])
    assert world.asked == [('u', ['rec'])]
