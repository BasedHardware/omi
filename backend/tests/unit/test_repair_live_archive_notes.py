import asyncio
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from scripts import repair_live_archive as tool
from scripts import repair_go_late_audio_dead_letters as quiet
from tests.unit.fixtures.live_archive_repair import (  # noqa: F401
    CARD,
    COMMON,
    JOB,
    LEDGER,
    ROW,
    SPEECH,
    START,
    USER,
    blob,
    cli,
    fail_commit,
    failed_card,
    heard,
    setup,
    word,
)
from utils.conversations.finalizer import _record_registration_required


def watch_effects(monkeypatch, effects, *more):
    from utils.conversations import process_conversation as processor

    for name in (
        'trigger_conversation_apps',
        '_save_action_items',
        '_extract_memories',
        'submit_with_context',
        'conversation_created_webhook',
        'dispatch_primary_notes_refresh',
        *more,
    ):
        monkeypatch.setattr(processor, name, effects)


@pytest.mark.parametrize(
    'count,finished,shared,silent', [(13, 0, 2, False), (13, 0, 2, True), (8, 4, 5, False), (1, 0, 0, False)]
)
def test_measured_recordings_existing_notes_stay_unchanged(setup, cli, monkeypatch, count, finished, shared, silent):
    rows = setup.db.rows
    rows.pop(CARD, None)
    row = rows[ROW]
    row.update(
        claims=[],
        finished_at=START + timedelta(seconds=20 * count),
        transcript_segments=[word('old', 7, 20 * count)],
        has_content=True,
    )
    setup.bucket.list_blobs = lambda **kw: [blob(0, 20 * count)]
    rows[USER + '/conversations/other'] = dict(COMMON)
    cards = []
    for i in range(count):
        cid = f'c{i}'
        start = START + timedelta(seconds=i * 20)
        key = USER + '/conversations/' + cid
        cards.append(key)
        card = rows[key] = failed_card(cid, start, i in (0, 1, 2, 4, 5) if finished else i < shared)
        if i < finished:
            card.update(
                v3_notes_written=True,
                summary_covers_through=card['finished_at'],
                v3_process_failed=False,
                v3_process_failure_reason=None,
                tile_state='done',
            )
            card['structured'].update(overview='Original notes', sections=[{'title': 'Existing'}])
        elif count == 13 and i == 1:
            card.update(v3_notes_written=True, summary_covers_through=None)
        row['claims'].append(dict(conversation_id=cid, start=start, end=card['finished_at']))
    setup.paid.side_effect = lambda *_: [] if silent else [word(start=0, end=7)]
    before = deepcopy(rows)
    plan = cli('plan')
    report = plan['rows'][0]
    assert report['audio_seconds'] == 7 and report['uncovered_seconds'] == 0
    assert report['cards_finished'] == finished and report['cards_to_release'] == count - finished
    assert report['cards_getting_words'] == 1 and report['reads'] > count
    result = cli('apply', '--execute', '--approve', plan['approval'])['rows'][0]
    assert result['outcome'] == ('no_speech' if silent else 'words')
    assert result.get('words_in_finished_card', 0) == int(bool(finished))
    assert rows[ROW][tool.MARK]['state'] == 'completed'
    assert rows[ROW]['finalization_status'] == 'completed' and not _record_registration_required(rows[ROW])
    assert sum(bool(rows[k].get('v3_process_pending')) for k in cards) == count - finished
    assert setup.item().finish(False, True) == 'waiting'
    for key in cards:
        process_card(setup.db, key, monkeypatch)
    for key in cards[:finished]:
        assert all(rows[key][k] == v for k, v in before[key].items() if k != 'transcript_segments')
        assert not any(rows[key].get(k) for k in ('v3_process_pending', 'v3_created_pending', 'v3_pending'))
        assert (
            heard(tool.segments('secret', rows[key]))
            == ([word(start=0, end=7)] if key == cards[0] else []) + before[key]['transcript_segments']
        )
    for key in cards[finished:]:
        assert rows[key]['v3_notes_written'] and rows[key]['structured']['overview']
        assert rows[key]['structured']['title'] == 'Station budget'
    for action, outcome in [('settle', 'notes_landed'), ('undo', 'undone'), ('purge', 'purged')]:
        approval = cli(action)['approval']
        assert LEDGER in rows
        assert cli(action, '--execute', '--approve', approval)['rows'][0]['outcome'] == outcome
    assert LEDGER not in rows
    assert 'approval' not in cli('apply')
    assert all(rows[k] == before[k] for k in cards)
    assert {k: v for k, v in rows[ROW].items() if k != tool.MARK} == before[ROW]
    assert setup.paid.call_count == 1


def process_card(db, key, monkeypatch):
    from database import conversations, conversations_v3 as store, conversations_v3_leases as leases
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreSnapshot
    from utils.conversations import media_disclosure, process_conversation as processor
    from utils.conversations.v3 import service
    from models.structured import Structured

    client = StrictFirestore()
    client.rows.update({tuple(k.split('/')): deepcopy(v) for k, v in db.rows.items()})
    monkeypatch.setattr(store, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(leases, 'get_firestore_client', lambda: client)
    # Which words a deletion takes from a card has its own tests. No conversation is deleted here.
    monkeypatch.setattr(media_disclosure, 'read_card', lambda _uid, _cid, row, **_: media_disclosure.CardRead(row))
    monkeypatch.setattr(media_disclosure, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(StrictFirestoreSnapshot, 'update_time', db.times.get(key, START), raising=False)
    monkeypatch.setattr(StrictFirestoreSnapshot, 'id', property(lambda snap: snap.to_dict()['id']))
    monkeypatch.setattr(conversations, 'db', client)
    monkeypatch.setattr(processor, '_enrich_meeting_context', lambda *_: None)
    monkeypatch.setattr(processor, 'resolve_speakers_for_processing', lambda *a, **kw: False)
    monkeypatch.setattr(processor, '_conversation_people', lambda *_: [])
    monkeypatch.setattr(processor, 'save_structured_vector', Mock())
    model = Structured(
        title='New title',
        action_items=[dict(description='Send the budget')],
        overview='The team agreed to meet tomorrow.',
        sections=[dict(heading='Plan', body_markdown='Meet tomorrow.')],
    )
    generate = Mock(return_value=(model, False))
    monkeypatch.setattr(processor, '_get_structured', generate)
    effects = Mock()
    watch_effects(monkeypatch, effects)
    cid = db.rows[key]['id']
    assert asyncio.run(service.summarise('secret', cid)) == 'done'
    assert generate.call_count == int(bool(db.rows[key].get('v3_process_pending')))
    assert not any('action_items' in path for path in client.rows)
    effects.assert_not_called()
    db.rows[key] = client.rows[tuple(key.split('/'))]
    if generate.called:
        db.times[key] = datetime.now(timezone.utc)
    row = db.rows[key]
    assert not row.get('v3_created_pending') and bool(row.get('v3_memory_pending')) == generate.called
    # The memory stage has its own tests. Once it has read the notes, only its receipt fields are left.
    for field in [field for field in row if field.startswith('v3_memory_')]:
        del row[field]


def test_enhanced_settle(setup, monkeypatch):
    from utils import encryption

    setup.mod.encryption = encryption
    for key in (USER, ROW, CARD):
        setup.db.rows[key]['data_protection_level'] = 'enhanced'
    card = setup.db.rows[CARD]
    card.update(tool.transcript(setup.mod, 'secret', card, []))
    assert setup.run() == 'words'
    process_card(setup.db, CARD, monkeypatch)
    assert setup.item().finish(False, True) == 'notes_landed'
    assert setup.item().finish(True, True) == 'undone'
    assert setup.db.rows[CARD] == card


def test_settle_waits_for_memories_and_allows_resolved_speakers(setup, monkeypatch):
    assert setup.run() == 'words'
    process_card(setup.db, CARD, monkeypatch)
    card = setup.db.rows[CARD]
    # The quiet worker may recognise voices while it writes the notes.
    words = tool.segments('secret', card)
    for line in words:
        line.update(speaker='SPEAKER_7', speaker_id=7, speaker_id_scope='conversation:card')
    card.update(transcript_segments=words, transcript_segments_compressed=False, v3_memory_pending=True)
    assert setup.item().finish(False, True) == 'waiting'
    assert 'settled' not in read_history(setup)
    del card['v3_memory_pending']
    words[0]['text'] += ' changed'
    with pytest.raises(tool.Refused, match='changed'):
        setup.item().finish(False, True)
    words[0]['text'] = words[0]['text'].removesuffix(' changed')
    assert setup.item().finish(False, True) == 'notes_landed'


def read_history(setup):
    item = setup.item()
    item.read(None)
    return item.history


@pytest.mark.parametrize('fixture', ['setup', 'plain'])
def test_second_run_does_not_pay_twice(request, fixture):
    setup = request.getfixturevalue(fixture)
    setup.run()
    with pytest.raises(tool.Refused, match='claimed'):
        setup.run()
    assert setup.paid.call_count == 1
    if fixture == 'plain':
        setup.model.assert_called_once()


@pytest.fixture
def plain(setup, monkeypatch):
    from models.structured import Structured
    from utils.conversations import process_conversation as processor

    row = setup.db.rows[ROW]
    row.update(id='rec', created_at=START, structured={'title': 'Original', 'action_items': [{'description': 'Old'}]})
    plain_job = setup.db.rows[JOB]
    plain_job.update(status='completed', live_archive_wait_started_at=START, completed_at=START + timedelta(minutes=11))
    row['finalization_status'] = 'completed'
    del row['claims']
    setup.db.rows.pop(CARD)
    monkeypatch.setattr(processor.notification_db, 'get_user_time_zone', lambda *_: 'UTC')
    monkeypatch.setattr(processor, 'resolve_output_language', lambda *_: 'en')
    monkeypatch.setattr(processor, 'conversation_known_spellings', lambda *_: [])
    setup.model = Mock(
        return_value=Structured(title='New', overview='Meeting notes', action_items=[dict(description='New')])
    )
    monkeypatch.setattr(processor, 'get_conversation_notes', setup.model)
    setup.effects = Mock()
    watch_effects(monkeypatch, setup.effects, 'save_structured_vector')
    return setup


@pytest.mark.parametrize('prior', [True, False])
def test_plain_quiet_finish(plain, prior):
    from utils.home_feed import projection

    row = plain.db.rows[ROW]
    if prior:
        row.update(projection.stamp('secret', row, 'conversation'))
        row['transcript_segments'] = [word('existing', 12, 18)]
    before = deepcopy(row)
    assert plain.run(False).startswith('append')
    plain.paid.assert_not_called()
    plain.model.assert_not_called()
    assert plain.run() == 'words'
    now = plain.db.rows[ROW]
    assert now['structured'] == {**before['structured'], 'overview': 'Meeting notes'}
    assert heard(tool.segments('secret', now)) == [word()] + before['transcript_segments']
    assert not now.get('discarded') and now['v3_quiet_repair']
    assert now['created_at'] == now['started_at'] == START
    if prior:
        assert now['home_sort_at'] == before['home_sort_at']
        assert projection.reveal_display('secret', now['home_display'])['preview'] == 'Meeting notes'
    else:
        assert 'home_sort_at' not in now
    assert not any(now.get(k) for k in ('v3_pending', 'recording', 'v3_derived', 'v3_memory_pending'))
    assert plain.item().finish(False, False) == 'notes_landed'
    assert plain.item().finish(True, True) == 'undone'
    assert {k: v for k, v in plain.db.rows[ROW].items() if k != tool.MARK} == before
    with pytest.raises(tool.Refused):
        plain.run()
    plain.paid.assert_called_once()
    plain.model.assert_called_once()
    plain.effects.assert_not_called()


@pytest.mark.parametrize(
    'change',
    [
        dict(discarded=True),
        dict(home_hidden=True),
        dict(home_list_visible=False),
        dict(recording=True, claims=[]),
        dict(v3_derived=True),
        dict(structured={}, transcript_segments=[word('existing', 12, 18)]),
        dict(structured={'title': '', 'overview': ''}, transcript_segments=[word('existing', 12, 18)]),
    ],
)
def test_unlisted_before_payment(plain, change):
    plain.db.rows[ROW].update(change)
    before = deepcopy(plain.db.rows)
    for apply in (False, True):
        with pytest.raises(tool.Refused, match='hidden' if change.get('discarded') else 'would_add_item'):
            plain.run(apply)
    assert plain.db.rows == before
    plain.model.assert_not_called()
    plain.paid.assert_not_called()


@pytest.mark.parametrize('structured', [{'title': 'Original', 'overview': 'Original notes'}, {'title': 'Original'}, {}])
def test_failed_plain_row_stays_out_of_home(plain, structured):
    # Home hides a failed plain row, but the conversation list shows it. A repair fills it in and keeps both.
    row = plain.db.rows[ROW]
    row.update(finalization_status='dead_letter', structured=structured)
    row['transcript_segments'] = [word('existing', 12, 18)]
    before = deepcopy(row)
    assert tool.shown(row) == (True, False)
    assert plain.run() == 'words'
    now = plain.db.rows[ROW]
    assert tool.shown(now) == (True, False)
    assert now['finalization_status'] == 'dead_letter'
    assert now['structured'].get('overview') == structured.get('overview', 'Meeting notes')
    assert plain.item().finish(False, False) == 'notes_landed'
    assert plain.item().finish(True, True) == 'undone'
    assert {k: v for k, v in plain.db.rows[ROW].items() if k != tool.MARK} == before


def test_recording_is_not_a_list_item(plain):
    from database import conversations, conversations_v3_rederive, home_feed
    from utils.home_feed import projection

    row = plain.db.rows[ROW]
    row.update(recording=True, claims=[], v3_pending=False)
    row.update(projection.stamp('secret', row, 'conversation'))
    assert not home_feed.is_home_visible(row)
    assert not conversations.is_visible_conversation(row, presentation=True)
    assert not conversations.is_visible_conversation(row)
    row.update(transcript_segments=[word()], v3_quiet_repair=True, has_content=True)
    assert quiet.policy.builder_eligible(row)
    assert conversations_v3_rederive.live_source_block(row) is None


def test_existing_notes_stay_unchanged(plain):
    row = plain.db.rows[ROW]
    row['structured']['overview'] = 'Old notes'
    assert plain.run() == 'words'
    assert plain.db.rows[ROW]['structured'] == row['structured']
    plain.model.assert_not_called()
    assert plain.item().finish(False, False) == 'notes_landed'


def test_plain_uncertain_notes(plain):
    from fastapi import HTTPException

    plain.model.side_effect = RuntimeError('lost response')
    with pytest.raises(HTTPException):
        plain.run()
    with pytest.raises(tool.Refused, match='notes_uncertain'):
        plain.run()
    plain.paid.assert_called_once()
    plain.model.assert_called_once()


def test_plain_resume_after_account_change(plain):
    def revoke(*args, **kwargs):
        plain.db.rows[USER]['private_cloud_sync_enabled'] = False
        return plain.model.return_value

    plain.model.side_effect = revoke
    with pytest.raises(tool.Refused):
        plain.run()
    assert not plain.db.rows[ROW]['transcript_segments']
    plain.db.rows[USER]['private_cloud_sync_enabled'] = True
    with pytest.raises(tool.Refused, match='notes_uncertain'):
        plain.run()
    plain.paid.assert_called_once()
    plain.model.assert_called_once()


def test_plain_edit_after_settle(plain):
    assert plain.run() == 'words'
    assert plain.item().finish(False, True) == 'notes_landed'
    plain.db.rows[ROW]['structured']['overview'] = 'Edited after settle'
    plain.db.times[ROW] = datetime.now(timezone.utc)
    with pytest.raises(tool.Refused, match='changed'):
        plain.item().finish(True, True)


@pytest.mark.parametrize('prior', [True, False])
def test_plain_silence(plain, prior):
    if prior:
        plain.db.rows[ROW]['transcript_segments'] = [word('existing', 12, 18)]
    plain.paid.side_effect = lambda *_: []
    assert plain.run() == 'no_speech'
    assert plain.model.call_count == int(prior)
    assert plain.item().finish(False, False) == ('notes_landed' if prior else 'settled_without_full_notes')
    assert plain.item().finish(True, True) == 'undone'


def test_plain_enhanced(plain):
    from utils import encryption

    plain.mod.encryption = encryption
    plain.db.rows[USER]['data_protection_level'] = 'enhanced'
    plain.db.rows[ROW]['data_protection_level'] = 'enhanced'
    assert plain.run() == 'words'
    row = plain.db.rows[ROW]
    assert SPEECH not in row['transcript_segments']
    assert heard(tool.segments('secret', row)) == [word()]
    assert plain.item().finish(False, False) == 'notes_landed'
    assert plain.item().finish(True, True) == 'undone'


@pytest.mark.parametrize('step', ['notes_intent', 'notes_result'])
def test_crash_after_notes_commit(plain, monkeypatch, step):
    with monkeypatch.context() as m:
        fail_commit(m, step, after=True)
        with pytest.raises(OSError):
            plain.run()
    item = plain.item()
    item.read(None)
    assert item.history[step]
    assert b'Meeting notes' not in plain.db.rows[item.ledger.path]['payload']
    if step == 'notes_intent':
        with pytest.raises(tool.Refused, match='notes_uncertain'):
            plain.run()
        plain.model.assert_not_called()
    else:
        assert plain.run() == 'words'
        assert plain.db.rows[ROW]['structured']['overview'] == 'Meeting notes'
        plain.model.assert_called_once()
    plain.paid.assert_called_once()


@pytest.mark.parametrize('existing', [False, True])
def test_plain_numbered_plan_settle_and_undo(plain, cli, existing):
    row = plain.db.rows[ROW]
    if existing:
        row['notes'] = 'Original'
    before = deepcopy(row)
    plan = cli('plan')
    (detail,) = plan['rows']
    assert detail['number'] == 1 and detail['notes_to_write'] == int(not existing)
    plain.model.assert_not_called()
    plain.paid.assert_not_called()
    for action, outcome in [('apply', 'words'), ('settle', 'notes_landed'), ('undo', 'undone')]:
        approval = plan['approval'] if action == 'apply' else cli(action)['approval']
        assert cli(action, '--execute', '--approve', approval)['totals'][outcome] == 1
    assert {k: v for k, v in plain.db.rows[ROW].items() if k != tool.MARK} == before
    assert plain.model.call_count == int(not existing)


def test_plain_notes_bound_to_approval(plain, cli):
    approval = cli('plan')['approval']
    plain.db.rows[ROW]['notes'] = 'Existing'
    assert cli('apply', '--execute', '--approve', approval, code=1)['totals']['approval']
    plain.paid.assert_not_called()
    plain.model.assert_not_called()


def test_plain_notes_budget_before_payment(plain):
    plain.db.rows[ROW]['padding'] = 'x' * 980_000
    with pytest.raises(tool.Refused, match='ledger_size'):
        plain.run()
    plain.paid.assert_not_called()
    plain.model.assert_not_called()
