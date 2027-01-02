import json
from collections import Counter
from copy import deepcopy
from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace as Obj
from unittest.mock import Mock

import pytest

from database import audio_timeline
from database.batch_pipeline_privacy import privacy_owner_key
from scripts import repair_live_archive as tool
from scripts import repair_go_late_audio_dead_letters as quiet
from tests.unit.fixtures import live_archive_repair
from tests.unit.fixtures.live_archive_repair import (
    CARD,
    COMMON,
    JOB,
    LEDGER,
    PICK,
    ROW,
    SPEECH,
    START,
    USER,
    Ref,
    blob,
    fail_commit,
    failed_card,
    heard,
    word,
)
from utils.conversations.finalizer import _record_registration_required

setup, cli = live_archive_repair.setup, live_archive_repair.cli


@pytest.mark.parametrize('group', ['A', 'B'])
def test_undo_restores_exactly_what_was_there(setup, group):
    row = setup.db.rows[ROW]
    row.update(discarded=False, structured={'title': 'unchanged'}, notes='original')
    if group == 'B':
        row['transcript_segments'] = [word('existing', 12, 18)]
    before = deepcopy(row)
    assert setup.run(False) == 'append_if_speech'
    assert setup.run() == 'words'
    now = setup.db.rows[ROW]
    assert heard(tool.segments('secret', now)) == [word()] + before['transcript_segments']
    assert not now['discarded'] and not _record_registration_required(now)
    assert now['notes'] == 'original' and now['structured'] == before['structured'] and now['started_at'] == START
    assert setup.item().finish(False, True) == 'waiting'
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


def test_uncertain(setup):
    setup.paid.side_effect = RuntimeError('lost response')
    with pytest.raises(RuntimeError):
        setup.run()
    with pytest.raises(tool.Refused, match='claimed'):
        setup.run()
    assert setup.paid.call_count == 1


def test_resume(setup, monkeypatch):
    with monkeypatch.context() as m:
        fail_commit(m, 'write')
        with pytest.raises(OSError):
            setup.run()
    assert setup.run() == 'words'
    assert setup.paid.call_count == 1


@pytest.mark.parametrize('phase', ['claim', 'staged', 'write', 'settled', 'undo'])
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
        (CARD, {'uses_custom_stt': True}),
        (CARD, {'private_cloud_sync_enabled': False}),
        (CARD, {'requires_byok': True}),
        (CARD, {'listen_finalization_requires_byok': True}),
        (CARD, {'data_protection_level': 'private'}),
        (ROW, {'listen_finalization_requires_byok': True}),
        (ROW, {'deleted': True}),
        (ROW, {'discarded': True}),
        (ROW, {'user_title': 'edit'}),
        (JOB, {'requires_byok': True}),
    ],
)
def test_refusal_inside_transaction(setup, phase, path, change, monkeypatch):
    item = setup.item()
    item.read(None)
    monkeypatch.setattr(quiet.legal_holds, 'validate_legal_hold_snapshot', lambda s: s.to_dict())
    setup.db.rows.setdefault(path, {}).update(change)
    item.history['result'] = []
    with pytest.raises(tool.Refused):
        item.commit(phase, {'rec': {'touched': True}})
    assert 'touched' not in setup.db.rows[ROW]


@pytest.mark.parametrize('written', [True, False])
def test_card(setup, written, cli):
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
    if written:
        setup.item().finish(True, True)
        flag = '--reapply-undone'
        cli('apply', flag, '--execute', '--approve', cli('plan', flag)['approval'])
    card = setup.db.rows[CARD]
    assert card['v3_quiet_repair'] and card['v3_process_pending'] and not quiet.policy.created_eligible(card)
    assert heard(tool.segments('secret', card)) == [word()]
    assert setup.item().finish(False, True) == 'waiting'

    item = setup.item()
    item.read(None)
    card['v3_process_fingerprint'] = item.history['write_intent']['inputs']['card']
    card.update(
        v3_notes_written=written,
        v3_process_pending=False,
        tile_state='done',
        summary_covers_through=card['finished_at'],
    )
    setup.db.times[CARD] = datetime.now(timezone.utc)
    card['user_title'] = 'edited'
    with pytest.raises(tool.Refused):
        setup.item().finish(False, True)
    del card['user_title']
    assert setup.item().finish(False, True) == ('notes_landed' if written else 'settled_without_full_notes')
    if not written:
        assert setup.item().finish(True, True) == 'undone'
        assert setup.db.rows[CARD]['v3_process_failed'] and not setup.db.rows[CARD]['transcript_segments']
        return
    card['unrelated'] = 'edit'
    setup.db.times[CARD] = datetime.now(timezone.utc)
    with pytest.raises(tool.Refused):
        setup.item().finish(True, True)
    assert setup.db.rows[ROW]['has_content']


def test_redacted_bad_arguments(capsys):
    assert tool.main(['--unexpected', 'secret']) == 1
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
    tool.find(db, setup.bucket, START, cap, totals)
    assert totals['dead_letter'] + totals['completed'] == len(expected)
    assert totals['reads'] <= cap
    if cap == 20:
        db.rows[ROW].update(claims=[], structured={'title': 'Original'})
        db.rows[USER + '/conversations/late'].update(claims=[], recording=True)
        totals = Counter()
        tool.find(db, setup.bucket, START, cap, totals)
        assert totals['plain'] == totals['dead_letter'] == totals['would_add_item'] == 1
        assert not totals['completed']


def test_enhanced_reuses_codec(setup):
    from utils import encryption

    mod = Obj(encryption=encryption)
    row = {'data_protection_level': 'enhanced'}
    row.update(tool.transcript(mod, 'secret', row, [word()]))
    assert SPEECH not in row['transcript_segments']
    assert heard(tool.segments('secret', row)) == [word()]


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


def test_approval(setup, cli):
    approval = cli('apply')['approval']
    cli('apply', '--execute', '--approve', 'wrong', code=1)
    setup.db.times[ROW] = datetime.now(timezone.utc)
    cli('apply', '--execute', '--approve', approval, code=1)
    setup.paid.assert_not_called()
    assert LEDGER not in setup.db.rows


def test_pick(setup, cli, monkeypatch):
    assert cli('plan')['rows'][0]['outcome'] == 'append_if_speech'
    cli('plan', pick=PICK[:-16] + '0' * 16, code=1)
    monkeypatch.setattr(Ref, 'stream', lambda self, **kw: iter(self.docs * 2))
    cli('plan', code=1)
    setup.db.rows[JOB]['terminal_at'] += timedelta(minutes=1)
    cli('plan', code=1)


def test_one_dispatch_and_time_mapping(monkeypatch):
    from utils.stt import pre_recorded

    call = Mock(
        return_value=([dict(text='across', timestamp=[0.5, 1.1]), dict(text='after', timestamp=[1.2, 1.8])], 'en')
    )
    monkeypatch.setattr(pre_recorded, 'modulate_prerecorded_from_bytes', call)
    counts = Counter()
    result = tool.recognize((b'wav', 2, [{'start': 0, 'end': 2}], [[0, 16000, 0], [64000, 80000, 16000]]), counts)
    assert call.call_count == 1
    assert len(result) == 1 and result[0]['start'] == 4.2 and result[0]['end'] == 4.8
    assert counts == {'sent_seconds': 2, 'boundary_words_held': 1}


def test_recent_requires_completed_quiet_card():
    now = datetime.now(timezone.utc)
    card = dict(finished_at=now - timedelta(hours=2), v3_quiet_repair=True)
    assert 'too_recent' in quiet.outside({'c': card}, now, True)
    for state in ('claimed', 'held', 'undone'):
        assert 'too_recent' in quiet.outside({'c': {**card, tool.MARK: {'state': state}}}, now, True)
    assert not quiet.outside({'c': {**card, **tool.quiet_patch(card)}}, now, True)
    card['v3_unopened'] = True
    assert 'first_open' in quiet.outside({'c': {**card, **tool.quiet_patch(card)}}, now, True)


def test_hard_cap(cli):
    assert cli('apply', '--execute', *[v for i in range(6) for v in ('--pick', str(i))], code=1)['totals']['cap']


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


@pytest.mark.parametrize('hidden', [False, True])
def test_no_card_before_payment(setup, hidden):
    setup.db.rows[ROW].update(claims=[], recording=True, discarded=hidden)
    with pytest.raises(tool.Refused, match='hidden' if hidden else 'would_add_item'):
        setup.run()
    setup.paid.assert_not_called()


@pytest.mark.parametrize('status', [307, 400, 401, 429, 500, 503, 200, None])
def test_http_single_attempt(setup, monkeypatch, status):
    import httpx
    from utils.stt import pre_recorded

    monkeypatch.setenv('MODULATE_API_KEY', 'dummy')
    monkeypatch.setattr(pre_recorded, 'vendor_fail_fast_enabled', lambda: False)

    def send(self, request):
        calls.append(request.method)
        if status is None:
            raise httpx.ReadTimeout('lost')
        return httpx.Response(
            status, request=request, headers={'location': 'https://example.invalid'}, content=b'invalid'
        )

    calls = []
    monkeypatch.setattr(httpx.HTTPTransport, 'handle_request', send)
    monkeypatch.setattr(tool, 'recognize', setup.real_recognize)
    monkeypatch.setattr(tool, 'prepare', lambda *_: (b'wav', 2, [{'start': 0, 'end': 2}], [[0, 32000, 0]]))
    with pytest.raises(RuntimeError):
        setup.run()
    with pytest.raises(tool.Refused, match='claimed'):
        setup.run()
    assert calls == ['POST']


@pytest.mark.parametrize(
    'failure', [dict(status='failed'), dict(record_upload_failed=True), dict(finalization_status='dead_letter')]
)
def test_waits_for_other_recording(setup, failure):
    rows = setup.db.rows
    rows[CARD]['v3_recording_ids'].append('other')
    rows[USER + '/conversations/other'] = dict(COMMON, **failure)
    for apply in (False, True):
        item = setup.item()
        item.repair(setup.mod, setup.storage, apply)
        assert item.report['card_waits_for_other_recording'] == 1
        assert item.report['cards_getting_words'] == 1 and not item.report['cards_to_release']
    setup.preflight.assert_not_called()
    setup.enqueue.assert_not_called()
    assert rows[CARD]['v3_process_failed'] and not rows[CARD].get('v3_process_pending')
    assert heard(tool.segments('secret', rows[CARD]))[0] == word()
    assert setup.item().finish(False, True) == 'settled_without_full_notes'
    assert setup.item().finish(True, True) == 'undone'


def test_skip_per_card(setup):
    rows = setup.db.rows
    for cid, fields in [
        ('busy', dict(v3_process_pending=True)),
        ('locked', dict(is_locked=True)),
        ('edited', dict(user_title='mine')),
        ('discarded', dict(discarded=True)),
    ]:
        rows[ROW]['claims'].append(dict(rows[ROW]['claims'][0], conversation_id=cid))
        rows[USER + '/conversations/' + cid] = dict(failed_card(cid), **fields)
    before = deepcopy(rows)
    item = setup.item()
    item.repair(setup.mod, setup.storage, True)
    assert all(item.report['cards_left_' + r] == 1 for r in ('busy', 'edited', 'locked', 'discarded'))
    assert rows[CARD]['v3_process_pending']
    assert all(rows[k] == v for k, v in before.items() if k not in (ROW, CARD))


def test_blocker_race_before_write(setup, monkeypatch):
    rows = setup.db.rows
    rows[CARD]['v3_recording_ids'].append('other')
    original = tool.Recording.commit

    def race(self, step, patches):
        if step == 'write':
            rows[USER + '/conversations/other'] = dict(status='failed')
        original(self, step, patches)

    monkeypatch.setattr(tool.Recording, 'commit', race)
    with pytest.raises(tool.Refused, match='changed'):
        setup.run()
    assert not rows[CARD].get('v3_process_pending')
    assert setup.run() == 'words' and setup.paid.call_count == 1
    assert rows[CARD]['v3_process_failed']


def test_plan_intersection_and_apply_containment(setup):
    setup.db.rows[ROW]['claims'][0]['end'] = START + timedelta(seconds=3)
    plan = setup.item()
    plan.repair(setup.mod, setup.storage, False)
    assert plan.report['cards_getting_words'] == 1
    setup.run()
    assert setup.db.rows[CARD]['transcript_segments'] == failed_card('card')['transcript_segments']
    assert setup.db.rows[CARD]['v3_process_pending']


def test_hidden_recordings_are_refused(setup):
    setup.db.rows[ROW]['discarded'] = True
    setup.bucket.list_blobs = Mock(side_effect=AssertionError('read hidden audio'))
    with pytest.raises(tool.Refused, match='hidden'):
        setup.run(False)
    setup.paid.assert_not_called()


def test_expiry_and_encryption(setup):
    setup.db.rows[ROW]['transcript_segments'] = [word('existing private text', 14, 16)]
    setup.run()
    ledger = setup.db.rows[LEDGER]
    assert b'existing private text' not in ledger['payload']
    assert timedelta(days=29) < ledger['expires_at'] - datetime.now(timezone.utc) <= timedelta(days=30)
    ledger['expires_at'] = START
    with pytest.raises(tool.Refused, match='expired'):
        setup.item().finish(True, True)


def test_oversize_before_payment(setup):
    setup.db.rows[CARD]['notes'] = 'x' * 1_040_000
    with pytest.raises(tool.Refused, match='ledger_size'):
        setup.run()
    setup.paid.assert_not_called()


def test_lost_stage_never_retries(setup, monkeypatch):
    fail_commit(monkeypatch, 'staged')
    with pytest.raises(OSError):
        setup.run()
    with pytest.raises(tool.Refused, match='claimed'):
        setup.run()
    assert setup.paid.call_count == 1


@pytest.mark.parametrize(
    'action,count',
    [('plan', 1), ('plan', 2), ('apply', 2), ('apply', 3), ('apply', 4), ('apply', 5), ('retry-summaries', 1)],
)
def test_job_renderer_uses_serving_digest_and_only_validated_args(tmp_path, monkeypatch, action, count):
    import os
    from pathlib import Path
    import subprocess

    app = dict(
        image='gcr.io/based-hardware/backend@sha256:' + 'a' * 64,
        env=[dict(name='OMI_ENV_STAGE', value='prod'), dict(name='FIRESTORE_DATABASE_ID', value='omi-uc1')]
        + [
            dict(name=k, valueFrom=dict(secretKeyRef=dict(name=k, key='1')))
            for k in ('MODULATE_API_KEY', 'ENCRYPTION_SECRET')
        ],
    )
    revision = dict(
        metadata=dict(
            annotations={
                'run.googleapis.com/network-interfaces': '[{}]',
                'run.googleapis.com/vpc-access-egress': 'private-ranges-only',
            }
        ),
        spec=dict(
            serviceAccountName='backend-runtime@based-hardware.iam.gserviceaccount.com',
            containers=[dict(image='sidecar'), app],
        ),
    )
    fake = tmp_path / 'gcloud'
    fake.write_text("""#!/bin/bash
case "$2 $3" in
  'services describe') echo '{"status":{"traffic":[{"percent":100,"revisionName":"backend-sync-test"}]}}' ;;
  'revisions describe') echo "$REVISION" ;;
  'jobs replace') cat ;;
  'jobs execute')
    for arg in "$@"; do
      if [[ $arg == --args=* ]]; then
        args=${arg#--args=}
        [[ -z $(echo "$args" | tr ',' '\n' | sort | uniq -d) ]] || exit 2
        echo "$args"
        exit 0
      fi
    done
    exit 1 ;;
  *) exit 1 ;;
esac
""")
    fake.chmod(0o700)
    monkeypatch.setenv('PATH', str(tmp_path) + ':' + os.environ['PATH'])
    monkeypatch.setenv('REVISION', json.dumps(revision))
    cmd = ['bash', str(Path(tool.__file__).with_name('run_live_archive_repair.sh'))]
    assert subprocess.run(cmd + [action, '--pick', 'secret'], capture_output=True).returncode
    picks = [PICK] + [PICK[:-16] + f'{i:016x}' for i in range(1, count)]
    original = [action] + [arg for pick in picks for arg in ('--pick', pick)]
    if action in ('plan', 'apply') and count == 2:
        original.insert(1, '--reapply-undone')
    assert subprocess.run(cmd + [action, '--reapply-undone'], capture_output=True, check=False).returncode
    if action == 'apply':
        original.extend(['--execute', '--approve', 'b' * 64])
    result = subprocess.run(cmd + original, capture_output=True, text=True, check=True)
    spec, args = result.stdout.strip().rsplit('\n', 1)
    execution = json.loads(spec)['spec']['template']['spec']
    task = execution['template']['spec']
    assert execution['taskCount'] == execution['parallelism'] == 1 and task['maxRetries'] == 0
    assert task['serviceAccountName'] == revision['spec']['serviceAccountName']
    assert task['containers'][0]['image'] == app['image'] and task['containers'][0]['env'] == app['env']
    assert all(pick not in spec for pick in picks) and 'b' * 64 not in spec
    module_flag, module, *emitted = args.split(',')
    assert (module_flag, module) == ('-m', 'scripts.repair_live_archive')
    prefix = [action] + (['--reapply-undone'] if '--reapply-undone' in original else [])
    assert emitted[: count + len(prefix)] == [*prefix, *(f'--pick={pick}' for pick in picks)]

    run = Mock(return_value=None)
    monkeypatch.setattr(tool, 'run', run)
    assert tool.main(original) == tool.main(emitted) == 0
    assert run.call_args_list[0].args[0] == run.call_args_list[1].args[0]


def test_errors_do_not_log_or_print_private_data(setup, cli, caplog):
    import logging
    import sys

    def fail(*args):
        print(SPEECH)
        print('secret', file=sys.stderr)
        logging.critical(SPEECH)
        raise RuntimeError('secret')

    setup.paid.side_effect = fail
    cli('apply', '--execute', '--approve', cli('plan')['approval'], code=1)
    assert SPEECH not in caplog.text


def test_hidden_plan_and_claim_race(setup, cli, monkeypatch):
    setup.db.rows[ROW]['discarded'] = True
    assert cli('plan', code=1)['rows'][0]['outcome'] == 'hidden'
    setup.db.rows[ROW]['discarded'] = False
    approval = cli('plan')['approval']
    monkeypatch.setattr(tool, 'prepare', lambda *_: setup.db.rows[ROW].update(discarded=True))
    # A refusal while writing fails the job and stops the batch.
    result = cli('apply', '--execute', '--approve', approval, code=1)
    assert result['rows'][0]['outcome'] == 'hidden' and result['totals']['failed_closed'] == 1
    assert LEDGER not in setup.db.rows
    setup.paid.assert_not_called()


def test_timed_out_pick_uses_wait_start(setup, cli):
    setup.db.rows[JOB].update(
        status='completed',
        terminal_at=START + timedelta(minutes=11),
        live_archive_wait_started_at=START,
        completed_at=START + timedelta(minutes=11),
    )
    assert cli('plan')['rows'][0]['outcome'] == 'append_if_speech'


def test_changed_audio_generation_invalidates_approval(setup, cli):
    approval = cli('plan')['approval']
    changed = blob(0, 20)
    changed.generation += 1
    setup.bucket.list_blobs = lambda **_: [changed]
    assert cli('apply', '--execute', '--approve', approval, code=1)['totals']['approval']
    setup.paid.assert_not_called()


@pytest.mark.parametrize('kind', ['conversation', 'plain'])
def test_new_audio_never_joins_an_existing_voice(setup, monkeypatch, kind):
    """The recognizer starts at SPEAKER_00 on every call; that label is not the SPEAKER_00 already named here."""
    from models.transcript_segment import TranscriptSegment
    from utils.speakers.display import display_participants, outline_speaker_labels

    rows = setup.db.rows
    named = dict(word('Hello, this is Ana', 12, 18), speaker_id=0, person_id='ana')
    rows[ROW].update(transcript_segments=[named], recording_speaker_scopes=[])
    rows[CARD]['transcript_segments'] = [named, dict(word('And Ben', 18, 19), speaker='SPEAKER_4')]
    setup.paid.side_effect = lambda *_: [word(), dict(word('Second voice', 9, 11), speaker='SPEAKER_01')]
    if kind == 'plain':
        rows[ROW].update(id='rec', created_at=START, structured={'title': 'T', 'overview': 'Kept'}, claims=[])
        del rows[CARD]
    assert setup.run() == 'words'

    stored = [tool.segments('secret', rows[k]) for k in (ROW, CARD) if k in rows]
    first_new = 1 if kind == 'plain' else 5
    for words in stored:
        new, old = words[:2], words[2:]
        assert old[0] == named
        # No id, label or scope in common, so naming one can't rename the other in any client.
        assert [w['speaker_id'] for w in new] == [first_new, first_new + 1]
        assert not {w['speaker'] for w in new} & {w['speaker'] for w in old}
        assert len({w['speaker_id_scope'] for w in new}) == 1 and new[0]['speaker_id_scope']
        assert not any(w.get('person_id') or w['is_user'] for w in new)
        # The notes prompt.
        lines = [TranscriptSegment(**w) for w in words]
        prompt = TranscriptSegment.segments_as_string(lines, people=[Obj(id='ana', name='Ana')])
        assert prompt.count('Ana:') == 1 and 'Ana: Hello, this is Ana' in prompt
        view = display_participants(lines, names={'ana': 'Ana'})
        assert len({view.for_segment(line).key for line in lines}) == len(lines)
        assert len(set(outline_speaker_labels(words))) == len(words)
    assert [w['speaker'] for w in stored[0][:2]] == [w['speaker'] for w in stored[-1][:2]]
    assert rows[ROW]['recording_speaker_scopes'] == [stored[0][0]['speaker_id_scope']]


def test_new_voice_skips_the_assistant_number():
    named = [dict(word(), speaker_id=98)]
    voices = [dict(word(), speaker=f'SPEAKER_{i:02d}') for i in range(3)]
    assert [w['speaker_id'] for w in tool.new_voices(voices, named, 'token')] == [100, 101, 102]


@pytest.mark.parametrize('deletion', ['span', 'send_blocked', 'claim', 'tombstone'])
def test_a_recording_with_a_deleted_part_is_refused(setup, cli, monkeypatch, deletion):
    """Its owner deleted or send-blocked one conversation. Those words must not come back."""
    rows = setup.db.rows
    approval = cli('plan')['approval']

    def delete():
        if deletion in ('span', 'send_blocked'):
            field = 'deleted_spans' if deletion == 'span' else 'send_blocked_spans'
            rows[ROW][field] = [dict(conversation_id='gone', start=START, end=START + timedelta(seconds=5))]
            return
        rows[ROW]['claims'].append(dict(conversation_id='gone', start=START, end=START + timedelta(seconds=5)))
        rows[USER + '/conversations/gone'] = dict(failed_card('gone'), deleted=deletion == 'claim')
        if deletion == 'tombstone':
            rows[USER + '/deleted_conversations/gone'] = {}

    delete()
    before = deepcopy(rows)
    read = Mock(side_effect=AssertionError('read audio'))
    monkeypatch.setattr(tool, 'prepare', read)
    monkeypatch.setattr(tool, 'listed', read)
    assert cli('plan', code=1)['rows'][0]['outcome'] == 'deleted_part'
    cli('apply', '--execute', '--approve', approval, code=1)
    assert rows == before
    setup.paid.assert_not_called()


@pytest.mark.parametrize('field', ['deleted_spans', 'send_blocked_spans'])
def test_a_delete_during_the_paid_call_stops_the_write(setup, field):
    def paid(*_):
        setup.db.rows[ROW][field] = [dict(conversation_id='gone', start=START, end=COMMON['finished_at'])]
        return [word()]

    setup.paid.side_effect = paid
    with pytest.raises(tool.Refused, match='deleted_part'):
        setup.run()
    assert not setup.db.rows[ROW]['transcript_segments'] and setup.db.rows[CARD] == failed_card('card')


def test_a_later_delete_blocks_undo(setup):
    setup.run()
    setup.db.rows[ROW]['deleted_spans'] = [dict(conversation_id='gone', start=START, end=COMMON['finished_at'])]
    setup.db.times[ROW] = datetime.now(timezone.utc)
    with pytest.raises(tool.Refused, match='changed'):
        setup.item().finish(True, True)


@pytest.mark.parametrize(
    'deletion',
    ['recording', 'recording_flag', 'recording_tombstone', 'span', 'card', 'card_flag', 'card_tombstone', 'moved_card'],
)
def test_purge_runs_as_soon_as_the_owner_deletes(setup, cli, deletion):
    """The log holds the new words, so an owner's delete must not leave them there for 30 days."""
    rows = setup.db.rows
    approval = cli('apply')['approval']
    cli('apply', '--execute', '--approve', approval)
    assert cli('purge', code=0)['rows'][0]['outcome'] == 'not_settled' and LEDGER in rows
    target = ROW if deletion.startswith('recording') else CARD
    if deletion.endswith('_tombstone'):
        rows[f"{USER}/deleted_conversations/{target.split('/')[-1]}"] = {}
    elif deletion.endswith('_flag'):
        rows[target]['deleted'] = True
    elif deletion == 'span':
        rows[ROW]['deleted_spans'] = [dict(conversation_id='gone', start=START, end=START + timedelta(seconds=5))]
    else:
        rows.pop(target)
    if deletion == 'moved_card':
        rows[ROW]['claims'] = []
    before = {k: v for k, v in deepcopy(rows).items() if k != LEDGER}
    dry = cli('purge')
    assert dry['rows'][0]['outcome'] == 'would_purge' and LEDGER in rows
    assert cli('purge', '--execute', '--approve', dry['approval'])['rows'][0]['outcome'] == 'purged'
    assert rows == before
    assert cli('purge')['rows'][0]['outcome'] == 'already_gone'


@pytest.mark.parametrize('days, outcome', [(6.9, 'not_settled'), (7.1, 'would_purge')])
def test_purge_after_seven_days_in_any_state(setup, cli, days, outcome):
    """An edit by the owner stops settle for good. Those words must not stay either."""
    setup.run()
    setup.db.rows[ROW]['user_title'] = 'edit'
    setup.db.rows[LEDGER]['expires_at'] -= timedelta(days=days)
    assert cli('purge')['rows'][0]['outcome'] == outcome


def test_purge_stops_for_a_legal_hold(setup):
    setup.run()
    setup.db.rows.pop(ROW)
    holds = quiet.legal_holds
    setup.db.rows['legal_holds/secret'] = dict(
        schema_version=holds.LEGAL_HOLD_SCHEMA_VERSION, issuer=min(holds._AUTHORIZED_ISSUERS), active=True
    )
    with pytest.raises(tool.Refused, match='legal_hold'):
        tool.Purge(setup.db, 'job', Counter(), Counter()).finish(False, True)
    assert LEDGER in setup.db.rows


@pytest.mark.parametrize('limit, fits', [(100_000, True), (100, False)])
def test_upload_size_is_checked_before_the_claim(setup, monkeypatch, limit, fits):
    from utils import encryption
    from utils.batch_pipeline import recovery_recognizers as rec

    monkeypatch.undo()
    audio = b'\1\0' * 320000
    mod = Obj(encryption=encryption, timeline=audio_timeline, source=Obj(read_reference=lambda *a, **kw: audio))
    monkeypatch.setattr(rec, 'inspect_audio', lambda obj, wav: (None, obj.duration_seconds, []))
    monkeypatch.setattr(rec, 'MODULATE_SAFE_UPLOAD_BYTES', limit)
    parts = tool.layout(COMMON, [], [blob(0, 20)], mod, {})
    if fits:
        assert tool.prepare(mod, None, 'secret', 'rec', parts)[0].startswith(b'fLaC')
        return
    with pytest.raises(tool.Refused, match='upload_size'):
        tool.prepare(mod, None, 'secret', 'rec', parts)


def test_summary_preflight_before_claim(setup, cli):
    before = deepcopy(setup.db.rows)
    approval = cli('plan')['approval']
    setup.preflight.assert_not_called()
    setup.preflight.side_effect = ValueError('secret')
    result = cli('apply', '--execute', '--approve', approval, code=1)
    assert result['totals']['summary_preflight'] == 1 and setup.db.rows == before
    setup.paid.assert_not_called()
    setup.enqueue.assert_not_called()


def test_summary_retry_after_commit(setup, cli):
    approval = cli('plan')['approval']
    setup.enqueue.assert_not_called()
    setup.enqueue.side_effect = RuntimeError('secret')
    result = cli('apply', '--execute', '--approve', approval, code=1)
    assert result['totals']['summary_tasks_failed'] == result['totals']['failed_closed'] == 1
    rows = setup.db.rows
    assert rows[ROW][tool.MARK]['state'] == 'completed'
    setup.enqueue.assert_called_once_with('secret', rows[CARD], source='summary_handoff', user_ended=False)
    before = deepcopy(rows)
    setup.enqueue.side_effect = None
    for created, key in [(True, 'summary_tasks_created'), (False, 'summary_tasks_deduped')]:
        setup.enqueue.reset_mock()
        setup.enqueue.return_value = created
        dry = cli('retry-summaries')
        assert dry['totals']['summaries_pending'] == 1
        setup.enqueue.assert_not_called()
        assert cli('retry-summaries', '--execute', '--approve', dry['approval'])['totals'][key] == 1
        setup.enqueue.assert_called_once()
        assert rows == before and setup.paid.call_count == 1
    setup.db.times[CARD] = datetime.now(UTC)
    assert cli('retry-summaries')['totals']['changed'] == 1
    rows[CARD]['v3_process_pending'] = False
    assert cli('retry-summaries')['totals']['summaries_pending'] == 0


@pytest.mark.parametrize('purged', [False, True])
def test_reapply_only_with_explicit_undone_pick(setup, cli, purged):
    rows = setup.db.rows
    setup.run()
    old = rows[ROW][tool.MARK]['token']
    assert setup.item().finish(True, True) == 'undone'
    if purged:
        cli('purge', '--execute', '--approve', cli('purge')['approval'])
    else:
        rows[LEDGER]['expires_at'] -= tool.RETENTION + timedelta(days=1)
    assert 'approval' not in cli('plan')
    assert 'approval' not in cli('retry-summaries')
    flag = '--reapply-undone'
    approval = cli('plan', flag)['approval']
    cli('apply', '--execute', '--approve', approval, code=1)
    start = datetime.now(UTC)
    result = cli('apply', flag, '--execute', '--approve', approval)
    assert result['totals']['summary_tasks_created'] == 1
    assert rows[ROW][tool.MARK]['token'] != old and setup.paid.call_count == 2
    assert rows[LEDGER]['expires_at'] >= start + tool.RETENTION
    assert cli('settle')['totals']['waiting'] == 1
    rows[LEDGER]['expires_at'] -= timedelta(days=6.9)
    assert cli('purge')['totals']['not_settled'] == 1
    rows[LEDGER]['expires_at'] -= timedelta(days=0.2)
    assert cli('purge')['totals']['would_purge'] == 1
    assert setup.item().finish(True, True) == 'undone'
    cli('purge', '--execute', '--approve', cli('purge')['approval'])
    assert LEDGER not in rows and rows[ROW][tool.MARK]['state'] == 'undone'
    assert setup.enqueue.call_count == 2


def test_reapply_rejects_missing_pick_and_active_intent(setup, cli, capsys):
    flag = '--reapply-undone'
    assert tool.main(['plan', flag]) == 1
    assert json.loads(capsys.readouterr().out)['totals']['reapply_requires_pick'] == 1
    assert cli('plan', flag, code=1)['totals']['not_undone']
    setup.run()
    for state in ('completed', 'claimed'):
        setup.db.rows[ROW][tool.MARK]['state'] = state
        assert cli('plan', flag, code=1)['totals']['not_undone']
    setup.db.rows[ROW][tool.MARK]['state'] = 'undone'
    assert cli('plan', flag, code=1)['totals']['prior_intent']
    del setup.db.rows[ROW][tool.MARK]
    assert cli('plan')['totals']['prior_intent']
    assert setup.paid.call_count == 1


def test_plain_with_existing_notes_needs_no_queue(setup):
    row = setup.db.rows[ROW]
    row.update(id='rec', created_at=START, structured={'title': 'Original', 'overview': 'Existing notes'})
    del row['claims']
    setup.db.rows.pop(CARD)
    assert setup.run() == 'words'
    setup.preflight.assert_not_called()
    setup.enqueue.assert_not_called()


def test_new_release_after_staging_requires_checked_resume(setup, monkeypatch):
    rows = setup.db.rows
    rows[CARD]['v3_recording_ids'].append('other')
    other = USER + '/conversations/other'
    rows[other] = {'status': 'failed'}
    commit = tool.Recording.commit

    def unblock(self, step, patches):
        commit(self, step, patches)
        if step == 'staged':
            rows[other] = dict(COMMON)

    monkeypatch.setattr(tool.Recording, 'commit', unblock)
    with pytest.raises(tool.Refused, match='changed'):
        setup.run()
    setup.preflight.assert_not_called()
    setup.enqueue.assert_not_called()
    assert setup.run(False) == 'resume_staged'
    assert setup.run() == 'words'
    setup.preflight.assert_called_once()
    setup.enqueue.assert_called_once()
    setup.paid.assert_called_once()
