from collections import Counter
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as Obj
from unittest.mock import Mock

import pytest

from database import audio_timeline
from database.batch_pipeline_privacy import privacy_owner_key
from scripts import repair_live_archive as tool
from scripts import repair_go_late_audio_dead_letters as quiet
from utils.conversations.finalizer import _record_registration_required

START = datetime.now(timezone.utc) - timedelta(days=6)
USER = 'users/secret'
ROW = USER + '/conversations/rec'
CARD = USER + '/conversations/card'
JOB = tool.JOBS + '/job'
COMMON = dict(
    data_protection_level='standard',
    private_cloud_sync_enabled=True,
    status='completed',
    started_at=START,
    finished_at=START + timedelta(seconds=20),
)
SPEECH = (
    'We decided to meet at the station tomorrow morning to discuss the new budget and finalize our plans for next week.'
)


def word(text=SPEECH, start=1, end=8):
    return dict(text=text, start=start, end=end, speaker='SPEAKER_00')


def blob(start, end, sync=False):
    return Obj(
        name=f'chunks/secret/rec/{start}.batch.enc',
        generation=123,
        metadata=dict(
            v2_start=START.timestamp() + start,
            v2_samples=(end - start) * 16000,
            v2_sample_rate=16000,
            **({'rendition': 'sync-pcm-reencode'} if sync else {}),
        ),
    )


class Ref:
    def __init__(self, db, path):
        self.db, self.path, self.id = db, path, path.split('/')[-1]

    def collection(self, k):
        return Ref(self.db, self.path + '/' + k)

    document = collection

    def get(self, transaction=None, **kwargs):
        if transaction:
            assert not transaction.write_results
        data = deepcopy(self.db.rows.get(self.path))
        return Obj(
            reference=self,
            id=self.id,
            exists=data is not None,
            to_dict=lambda: deepcopy(data),
            update_time=self.db.times.get(self.path, START),
        )


class DB:
    def __init__(self):
        self.times = {}
        self.rows = {
            USER: dict(private_cloud_sync_enabled=True, data_protection_level='standard'),
            JOB: dict(
                uid='secret', conversation_id='rec', status='dead_letter', requires_byok=False, finalization_revision=1
            ),
            ROW: dict(
                **COMMON,
                record_lane_owner='batch_live_v1',
                finalization_job_id='job',
                finalization_revision=1,
                finalization_status='dead_letter',
                server_batch_audio_received=True,
                transcript_segments=[],
            ),
        }

    def collection(self, k):
        return Ref(self, k)

    def transaction(self, max_attempts):
        def write(ref, data):
            self.rows[ref.path] = deepcopy(data)
            self.times[ref.path] = datetime.now(timezone.utc)
            tx.write_results.append(Obj(update_time=self.times[ref.path]))

        tx = Obj(set=write, write_results=[])
        return tx


@pytest.fixture
def setup(tmp_path, monkeypatch):
    db = DB()
    monkeypatch.setattr(tool.core, 'LEDGER_ROOT', tmp_path)
    ledger = tool.core.Ledger(tmp_path / 'private', create=True)
    monkeypatch.setattr(tool.core.firestore, 'transactional', lambda f: f)
    monkeypatch.setattr(tool, 'prepare', lambda *a: None)

    def recognize(*args):
        assert db.rows[ROW][tool.MARK]['state'] == 'claimed'
        return [word()]

    paid = Mock(side_effect=recognize)
    monkeypatch.setattr(tool, 'recognize', paid)
    bucket = Obj(list_blobs=lambda **kw: [blob(0, 20)])
    storage = Obj(bucket=lambda name: bucket)
    mod = Obj(timeline=audio_timeline)

    def item():
        return tool.Recording(db, 'job', ledger, Counter(), Counter())

    yield Obj(
        db=db,
        ledger=ledger,
        paid=paid,
        item=item,
        run=lambda apply=True: item().repair(mod, storage, apply),
        bucket=bucket,
    )
    ledger.close()


@pytest.mark.parametrize('group', ['A', 'B', 'C'])
def test_append_undo_and_never_repay(setup, group):
    row = setup.db.rows[ROW]
    row.update(discarded=group == 'C', structured={'title': 'unchanged'}, notes='original')
    if group == 'B':
        row['transcript_segments'] = [word('existing', 12, 18)]
    before = deepcopy(row)
    assert setup.run(False) == ('append_and_assess' if group == 'C' else 'append_if_speech')
    assert setup.run() == 'words'
    now = setup.db.rows[ROW]
    assert tool.segments('secret', now) == before['transcript_segments'] + [word()]
    assert not now['discarded'] and not _record_registration_required(now)
    assert now['notes'] == 'original' and now['structured'] == before['structured'] and now['started_at'] == START
    assert setup.item().finish(False, False) == 'no_cards'
    assert setup.item().finish(True, False) == 'would_undo'
    assert setup.item().finish(True, True) == 'undone'
    assert {k: v for k, v in setup.db.rows[ROW].items() if k != tool.MARK} == before
    with pytest.raises(tool.Refused):
        setup.run()
    assert setup.paid.call_count == 1


def test_subtraction():
    report = {}
    parts = tool.layout(
        COMMON, [word('old', 3, 7)], [blob(0, 12), blob(4, 8, True), blob(10, 18)], Obj(timeline=audio_timeline), report
    )
    assert [(a / 16000, b / 16000) for a, b, *_ in parts] == [(0, 3), (8, 12), (12, 18)]
    assert all(ref['generation'] == 123 for *_, ref in parts)
    assert report == {'audio_seconds': 13, 'uncovered_seconds': 2, 'missing_bounds': 1}


@pytest.mark.parametrize('text,outcome', [('', 'no_speech'), ('Thank you', 'not_relevant'), ('um', 'not_relevant')])
def test_hidden(setup, text, outcome):
    setup.db.rows[ROW]['discarded'] = True
    setup.paid.side_effect = lambda *_: [word(text, 1, 1.4)] if text else []
    assert setup.run() == outcome
    assert setup.db.rows[ROW]['discarded']


def test_uncertain(setup):
    setup.paid.side_effect = RuntimeError('lost response')
    with pytest.raises(RuntimeError):
        setup.run()
    with pytest.raises(tool.Refused, match='claimed'):
        setup.run()
    assert setup.paid.call_count == 1


def test_resume(setup, monkeypatch):
    original = tool.Recording.commit

    def crash(self, step, *a):
        if step == 'write':
            raise OSError()
        original(self, step, *a)

    with monkeypatch.context() as m:
        m.setattr(tool.Recording, 'commit', crash)
        with pytest.raises(OSError):
            setup.run()
    assert setup.run() == 'words'
    assert setup.paid.call_count == 1


@pytest.mark.parametrize('phase', ['claim', 'write', 'undo'])
@pytest.mark.parametrize(
    'path,change',
    [
        ('account_deletions/secret', {'wipe_status': 'pending'}),
        (USER + '/deleted_conversations/rec', {}),
        ('batch_pipeline_privacy/' + privacy_owner_key('secret'), {'blocked': True}),
        ('legal_holds/secret', {'active': True}),
        (USER, {'private_cloud_sync_enabled': False}),
        (ROW, {'private_cloud_sync_enabled': False}),
        (ROW, {'is_locked': True}),
        (ROW, {'uses_custom_stt': True}),
        (ROW, {'listen_finalization_requires_byok': True}),
        (ROW, {'deleted': True}),
        (ROW, {'user_title': 'edit'}),
        (JOB, {'requires_byok': True}),
    ],
)
def test_refusal_inside_transaction(setup, phase, path, change, monkeypatch):
    item = setup.item()
    item.read(None)
    monkeypatch.setattr(quiet.legal_holds, 'validate_legal_hold_snapshot', lambda s: s.to_dict())
    setup.db.rows.setdefault(path, {}).update(change)
    with pytest.raises(tool.Refused):
        item.commit(phase, {'rec': {'touched': True}})
    assert 'touched' not in setup.db.rows[ROW]


@pytest.mark.parametrize('written', [True, False])
def test_card(setup, written):
    setup.db.rows[ROW]['claims'] = [dict(conversation_id='card', start=START, end=COMMON['finished_at'])]
    setup.db.rows[CARD] = dict(
        **COMMON,
        v3_derived=True,
        v3_recording_ids=['rec'],
        v3_process_failed=True,
        v3_process_failure_reason='transcription',
        transcript_segments=[],
    )
    setup.run()
    card = setup.db.rows[CARD]
    assert card['v3_quiet_repair'] and card['v3_process_pending'] and not quiet.policy.created_eligible(card)
    assert tool.segments('secret', card) == [word()]
    assert setup.item().finish(False, False) == 'waiting'
    from database.conversations_v3_processing import processing_hash

    card['v3_process_fingerprint'] = processing_hash({**card, 'transcript_segments': tool.segments('secret', card)})
    card.update(
        v3_notes_written=written,
        v3_process_pending=False,
        tile_state='done',
        summary_covers_through=card['finished_at'],
    )
    setup.db.times[CARD] = datetime.now(timezone.utc)
    card['user_title'] = 'edited'
    with pytest.raises(tool.Refused):
        setup.item().finish(False, False)
    del card['user_title']
    assert setup.item().finish(False, False) == ('notes_landed' if written else 'settled_without_full_notes')
    if not written:
        assert setup.item().finish(True, True) == 'undone'
        assert setup.db.rows[CARD]['v3_process_failed'] and not setup.db.rows[CARD]['transcript_segments']
        return
    card['unrelated'] = 'edit'
    with pytest.raises(tool.Refused):
        setup.item().finish(True, True)
    assert setup.db.rows[ROW]['has_content']


def test_redacted_limit(monkeypatch, capsys):
    monkeypatch.setenv('GCP_AGENT_TIER', 'prod-operator')
    assert tool.main(['apply', '--list', 'secret', '--limit', '6']) == 1
    assert 'secret' not in capsys.readouterr().out


@pytest.mark.parametrize('cap,expected', [(1, []), (3, ['job']), (20, ['job', 'expired'])])
def test_finder(setup, monkeypatch, cap, expected):
    db = setup.db
    db.rows[JOB]['terminal_at'] = START
    db.rows[tool.JOBS + '/expired'] = dict(
        db.rows[JOB],
        status='completed',
        conversation_id='late',
        live_archive_wait_started_at=START,
        completed_at=START + timedelta(minutes=11),
    )
    db.rows[USER + '/conversations/late'] = dict(
        db.rows[ROW], finalization_job_id='expired', finalization_status='completed'
    )

    class Query:
        def __init__(self, field):
            self.field = field

        def order_by(self, field):
            assert field == self.field
            self.docs = [Ref(db, k).get() for k, v in db.rows.items() if k.startswith(tool.JOBS + '/') and field in v]
            return self

        def limit(self, n):
            self.n = n
            return self

        def stream(self, **kw):
            return iter(self.docs[: self.n])

        def start_after(self, last):
            self.docs = self.docs[self.docs.index(last) + 1 :]
            return self

    monkeypatch.setattr(Ref, 'where', lambda self, filter: Query(filter.field_path), raising=False)
    totals = Counter()
    output = []
    tool.find(db, setup.bucket, START, cap, output, totals)
    assert [r['job'] for r in output] == expected
    assert totals['reads'] <= cap


def test_enhanced_reuses_codec(setup):
    from utils import encryption

    mod = Obj(encryption=encryption)
    row = {'data_protection_level': 'enhanced'}
    row.update(tool.transcript(mod, 'secret', row, [word()]))
    assert SPEECH not in row['transcript_segments']
    assert tool.segments('secret', row) == [word()]


def test_edit_during_payment(setup):
    def paid(*_):
        setup.db.times[ROW] = datetime.now(timezone.utc)
        setup.db.rows[ROW]['notes'] = 'edited'
        return [word()]

    setup.paid.side_effect = paid
    with pytest.raises(tool.Refused, match='changed'):
        setup.run()
    assert setup.db.rows[ROW]['notes'] == 'edited'
    assert not setup.db.rows[ROW]['transcript_segments']


def test_plan_small_list_and_redaction(setup, monkeypatch, capsys):
    import json

    setup.db.rows[ROW]['transcript_segments'] = [word('private utterance', 12, 18)]
    f = tool.core.Ledger(tool.core.LEDGER_ROOT / 'jobs', create=True)
    f.append(dict(job='job'))
    f.close()
    monkeypatch.setattr(tool.core.firestore, 'Client', lambda **kw: setup.db)
    monkeypatch.setattr(tool.core.storage, 'Client', lambda **kw: Obj(bucket=lambda *_: setup.bucket))
    monkeypatch.setattr(tool.core, 'runtime', lambda: Obj(timeline=audio_timeline))
    assert tool.main(['--list', 'jobs']) == 0
    out = capsys.readouterr().out
    assert 'secret' not in out and 'private utterance' not in out
    row = json.loads(out)['rows'][0]
    assert row['number'] == 1 and row['audio_seconds'] == 14 and row['uncovered_seconds'] == 0 and row['reads'] > 0
    setup.paid.assert_not_called()


def test_one_dispatch_and_time_mapping(monkeypatch):
    from utils.stt import pre_recorded

    call = Mock(
        return_value=([dict(text='across', timestamp=[0.5, 1.1]), dict(text='after', timestamp=[1.2, 1.8])], 'en')
    )
    monkeypatch.setattr(pre_recorded, 'modulate_prerecorded_from_bytes', call)
    counts = Counter()
    result = tool.recognize((b'wav', 2, [{'start': 0, 'end': 2}], [[0, 16000, 0], [64000, 80000, 16000]]), counts)
    assert call.call_count == 1 and call.call_args.kwargs['attempts'] == 2
    assert len(result) == 1 and result[0]['start'] == 4.2 and result[0]['end'] == 4.8
    assert counts == {'sent_seconds': 2, 'boundary_words_held': 1}


def test_recent_requires_completed_quiet_card():
    now = datetime.now(timezone.utc)
    card = dict(finished_at=now - timedelta(hours=2), v3_quiet_repair=True)
    assert 'too_recent' in quiet.outside({'c': card}, now, True)
    assert not quiet.outside({'c': {**card, **tool.quiet_patch(card)}}, now, True)
    card['v3_unopened'] = True
    assert 'first_open' in quiet.outside({'c': {**card, **tool.quiet_patch(card)}}, now, True)


def test_real_cap_and_opt_in(monkeypatch, tmp_path):
    monkeypatch.setattr(tool.core, 'LEDGER_ROOT', tmp_path)
    f = tool.core.Ledger(tmp_path / 'jobs', create=True)
    for i in range(7):
        f.append(dict(job=str(i)))
    f.close()
    monkeypatch.setattr(tool.core.firestore, 'Client', Mock())
    monkeypatch.setattr(tool.core.storage, 'Client', Mock())
    monkeypatch.setattr(tool.core, 'runtime', Mock())
    monkeypatch.setenv('MODULATE_API_KEY', 'dummy')
    monkeypatch.setenv('GCP_AGENT_TIER', 'prod-operator')
    applier = Mock(return_value='done')
    monkeypatch.setattr(tool.Recording, 'repair', applier)
    assert tool.main(['apply', '--list', 'jobs']) == 0
    assert applier.call_count == 5
    applier.reset_mock()
    assert tool.main(['apply', '--list', 'jobs', '--limit', '7', '--over-five']) == 0
    assert applier.call_count == 7


def test_source_window_and_pcm_join(monkeypatch):
    from utils import encryption
    from utils.batch_pipeline import recovery_recognizers as rec

    audio = bytes(range(200)) * 3200
    source = Mock(return_value=audio)
    mod = Obj(encryption=encryption, timeline=audio_timeline, source=Obj(read_reference=source))
    monkeypatch.setattr(rec, 'inspect_audio', lambda obj, wav: (None, obj.duration_seconds, []))
    start = START.timestamp()
    old = dict(word('known', 7, 8), audio_source=dict(type='sync', start=start + 5, end=start + 10))
    parts = tool.layout(COMMON, [old], [blob(0, 20)], mod, {})
    wav, seconds, spans, mapping = tool.prepare(mod, None, 'secret', 'rec', parts)
    assert seconds == 15 and mapping == [[0, 80000, 0], [160000, 320000, 80000]]
    assert wav[44:] == audio[:160000] + audio[320000:]
    assert source.call_count == 1 and source.call_args.args[1]['generation'] == 123
    assert tool.recognize((wav, seconds, spans, mapping), Counter()) == []


def test_changed_version_alone_blocks_transaction(setup):
    item = setup.item()
    item.read(None)
    setup.db.times[ROW] = datetime.now(timezone.utc)
    with pytest.raises(tool.Refused, match='changed'):
        item.commit('claim', {'rec': {tool.MARK: {'state': 'claimed'}}})
    assert tool.MARK not in setup.db.rows[ROW]


def test_apply_withdrawn_authority_before_undo(setup):
    setup.run()
    setup.db.rows[USER]['private_cloud_sync_enabled'] = False
    with pytest.raises(tool.Refused):
        setup.item().finish(True, True)
    assert setup.db.rows[ROW]['has_content']
