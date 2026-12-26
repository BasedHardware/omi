"""Operator re-transcription: selection closure, paid-once units, clocks, ledger and the write/undo codec.

Synthetic owner, rows and words only. Writes run through the real stored-transcript codec against a
small in-memory document store with update-time preconditions; privacy authority is stubbed.
"""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import importlib
import json
import os
import stat
from types import SimpleNamespace

import pytest

from scripts import conversation_retranscribe as rt
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreDocument
from database import recurring_voices

T0 = datetime(2026, 11, 26, 2, 0, tzinfo=timezone.utc)
OWNER = 'synthetic-owner'


@pytest.fixture
def codec(monkeypatch):
    monkeypatch.setenv('ENCRYPTION_SECRET', 'synthetic-retranscribe-test-key-1234567890')
    encryption = importlib.import_module('utils.encryption')
    monkeypatch.setattr(encryption, 'ENCRYPTION_SECRET', b'synthetic-retranscribe-test-key-1234567890')
    encryption.clear_derived_key_cache()
    yield encryption
    encryption.clear_derived_key_cache()


@pytest.fixture(autouse=True)
def admitted(monkeypatch):
    # Provider admission and key checks are exercised in test_unadmitted_unit_spends_nothing.
    monkeypatch.setattr(rt, 'admit_unit', lambda seconds: None)


@pytest.fixture
def ledger_dir(tmp_path):
    path = tmp_path / 'ledger'
    path.mkdir(mode=0o700)
    return path


def recording(rid, claims, **extra):
    return {
        'id': rid,
        'recording': True,
        'started_at': T0,
        'finished_at': T0 + timedelta(seconds=120),
        'claims': [{'conversation_id': cid} for cid in claims],
        '_v3_revision': 'r1',
        'data_protection_level': 'enhanced',
        **extra,
    }


def row(cid, sources, protected=None, **extra):
    stored = {
        'id': cid,
        'v3_recording_ids': list(sources),
        '_v3_revision': 'w1',
        'data_protection_level': 'enhanced',
        **extra,
    }
    if protected:
        return {**stored, '_v3_protected': protected}
    return {'id': cid, 'v3_recording_ids': [], '_v3_original': stored}


# ------------------------------------------------------------------------------------------- selection


def test_select_closes_over_shared_recordings():
    recordings = {
        'r1': recording('r1', ['a', 'b']),
        'r2': recording('r2', ['b', 'c']),
        'r3': recording('r3', ['d']),
    }
    existing = {
        'a': row('a', ['r1']),
        'b': row('b', ['r1', 'r2']),
        # c is boundary-protected: r2 stays, so b (needs r2) stays, so r1 (claimed by b) stays, so a stays.
        'c': row('c', ['r2'], protected='boundary'),
        'd': row('d', ['r3'], protected='edited'),
    }
    rows, sources, counts = rt.select(recordings, existing)
    assert set(rows) == {'d'} and set(sources) == {'r3'}
    assert counts['rows_kept_boundary'] == 1
    assert counts['recordings_kept_claimant_kept'] == 2
    assert counts['rows_kept_source_kept'] == 2


@pytest.mark.parametrize(
    'field',
    [
        'starred',
        'has_transcript_corrections',
        'photos',
        'folder_user_set',
        'manual_speaker_assignments',
        'manual_speaker_assignments_compressed',
    ],
)
def test_owner_choices_are_never_cleared(field):
    rows, sources, counts = rt.select(
        {'r1': recording('r1', ['a'])}, {'a': row('a', ['r1'], protected='edited', **{field: True})}
    )
    assert not rows and not sources
    assert counts['rows_kept_edited_' + field] == 1


@pytest.mark.parametrize(
    'extra,reason',
    [
        ({'deleted_spans': [{'start': T0, 'end': T0}]}, 'deleted_spans'),
        ({'uses_custom_stt': True}, 'custom_stt'),
        ({'manual_speaker_assignments': {'speakers': [{'speaker': 'SPEAKER_00'}]}}, 'manual_speaker_assignments'),
        ({'manual_speaker_assignments_compressed': 'receipt'}, 'manual_speaker_assignments'),
        ({'data_protection_level': 'e2ee'}, 'protection_level'),
        ({'is_locked': True}, 'locked'),
        ({'record_lane_owner': 'batch_live_v1'}, 'record_lane_unprojected'),
        (
            {
                'record_lane_owner': 'batch_live_v1',
                'record_projection_revision': 2,
                'home_transcription_pending_at': T0,
                'home_transcription_deadline_at': datetime.now(timezone.utc) + timedelta(minutes=5),
            },
            'record_lane_pending',
        ),
        (
            {
                'record_lane_owner': 'batch_live_v1',
                'record_projection_revision': 2,
                'home_transcription_pending_at': datetime.now(timezone.utc),
            },
            'record_lane_pending',
        ),
        (
            {
                'record_lane_owner': 'batch_live_v1',
                'record_projection_revision': 2,
                'home_transcription_deadline_at': datetime.now(timezone.utc) + timedelta(minutes=5),
            },
            'record_lane_pending',
        ),
        ({'record_lane_owner': 'batch_live_v1', 'record_projection_revision': 2}, 'record_lane_pending'),
        ({'finished_at': T0 + timedelta(hours=3)}, 'too_long'),
    ],
)
def test_source_refusals(extra, reason):  # noqa: D103
    rows, sources, counts = rt.select({'r1': recording('r1', ['a'], **extra)}, {'a': row('a', ['r1'])})
    assert not rows and not sources and counts['recordings_kept_' + reason] == 1


def test_edit_counts_name_what_apply_clears():
    stored = {
        'user_title': 'x',
        'user_corrections': 'y',
        'title_locked': True,
        'structured': {'overview': 'o', 'sections': [], 'action_items': [{'description': 't'}]},
        'v3_notes_written': True,
    }
    counts = rt.edit_counts({'a': {'_v3_original': stored}})
    assert counts == {
        'clear_user_title': 1,
        'clear_user_corrections': 1,
        'clear_title_locked': 1,
        'clear_edited_summary': 1,
        'clear_card_action_items': 1,
    }


def test_plan_digest_binds_revisions_and_window():
    rows = {'a': row('a', ['r1'])}
    sources = {'r1': recording('r1', ['a'])}
    base = rt.plan_digest(OWNER, T0, T0 + timedelta(hours=1), rows, sources)
    moved = {'r1': {**sources['r1'], '_v3_revision': 'r2'}}
    assert rt.plan_digest(OWNER, T0, T0 + timedelta(hours=1), rows, moved) != base
    assert rt.plan_digest(OWNER, T0, T0 + timedelta(hours=2), rows, sources) != base
    assert rt.plan_digest('other-owner', T0, T0 + timedelta(hours=1), rows, sources) != base


# ------------------------------------------------------------------------------------------- slices and words


def test_unit_words_paid_once_per_whole_unit(codec, ledger_dir):
    ledger = rt.Ledger(ledger_dir, OWNER)
    calls = []

    def call(pcm, seconds):
        calls.append(seconds)
        return [{'text': 'hi', 'timestamp': [10.0, 10.5], 'speaker': 'SPEAKER_00'}], 'en'

    pcm = bytes(int(1800 * 16000) * 2)
    words, paid = rt.unit_words(ledger, pcm, 1800.0, 1.0, call=call)
    assert paid == 1 and calls == [1800.0] and len(words) == 1
    words_again, paid_again = rt.unit_words(ledger, pcm, 1800.0, 1.0, call=call)
    assert paid_again == 0 and len(calls) == 1 and words_again == words
    assert ledger.spent_usd() == pytest.approx(rt.USD_PER_AUDIO_HOUR * 1800 / 3600, rel=1e-3)


def test_unit_words_refuse_non_monotonic_words(codec, ledger_dir):
    ledger = rt.Ledger(ledger_dir, OWNER)
    back = lambda pcm, s: (  # noqa: E731
        [
            {'text': 'b', 'timestamp': [5.0, 5.5], 'speaker': 'SPEAKER_00'},
            {'text': 'a', 'timestamp': [1.0, 1.5], 'speaker': 'SPEAKER_00'},
        ],
        'en',
    )
    with pytest.raises(rt.Refused, match='words_not_monotonic'):
        rt.unit_words(ledger, bytes(16000 * 2 * 10), 10.0, 1.0, call=back)


def test_unadmitted_unit_spends_nothing(codec, ledger_dir):
    ledger = rt.Ledger(ledger_dir, OWNER)

    def missing_key(seconds):
        raise RuntimeError('SONIOX_API_KEY missing')

    pcm = bytes(16000 * 2 * 10)
    with pytest.raises(rt.Refused, match='provider_not_admitted'):
        rt.unit_words(ledger, pcm, 10.0, 1.0, call=lambda *a: pytest.fail('dispatched'), admit=missing_key)
    assert ledger.spent_usd() == pytest.approx(0.0, abs=1e-9)
    ok = lambda pcm, s: ([{'text': 'x', 'timestamp': [1.0, 1.5], 'speaker': 'SPEAKER_00'}], 'en')  # noqa: E731
    assert rt.unit_words(ledger, pcm, 10.0, 1.0, call=ok)[1] == 1  # no stuck claim


def test_claim_without_result_is_never_paid_again(codec, ledger_dir):
    ledger = rt.Ledger(ledger_dir, OWNER)

    def crash(pcm, seconds):
        raise RuntimeError('provider timeout after submit')

    pcm = bytes(16000 * 2 * 10)
    with pytest.raises(rt.Refused, match='provider_failed_after_submit'):
        rt.unit_words(ledger, pcm, 10.0, 1.0, call=crash)
    with pytest.raises(rt.Refused, match='paid_attempt_unproven'):
        rt.unit_words(ledger, pcm, 10.0, 1.0, call=lambda *a: pytest.fail('paid twice'))


def test_unbilled_refusal_releases_its_claim_and_reservation(codec, ledger_dir):
    from utils.stt.soniox_batch import SonioxBatchError

    ledger = rt.Ledger(ledger_dir, OWNER)
    pcm = bytes(16000 * 2 * 10)

    def refused(pcm, seconds):
        error = SonioxBatchError('credit_refusal')
        error.submitted = False
        raise error

    with pytest.raises(rt.Refused, match='provider_refused_'):
        rt.unit_words(ledger, pcm, 10.0, 1.0, call=refused)
    assert ledger.spent_usd() == pytest.approx(0.0, abs=1e-9)
    ok = lambda pcm, s: ([{'text': 'x', 'timestamp': [1.0, 1.5], 'speaker': 'SPEAKER_00'}], 'en')  # noqa: E731
    words, paid = rt.unit_words(ledger, pcm, 10.0, 1.0, call=ok)
    assert paid == 1 and words[0]['text'] == 'x'


def test_budget_stops_before_dispatch(codec, ledger_dir):
    ledger = rt.Ledger(ledger_dir, OWNER)
    with pytest.raises(rt.Refused, match='budget_exhausted'):
        rt.unit_words(ledger, bytes(16000 * 2 * 600), 600.0, 0.001, call=lambda *a: pytest.fail('dispatched'))


def test_words_outside_their_slice_are_refused(codec, ledger_dir):
    ledger = rt.Ledger(ledger_dir, OWNER)
    bad = lambda pcm, s: ([{'text': 'x', 'timestamp': [0, s + 5], 'speaker': 'SPEAKER_00'}], 'en')  # noqa: E731
    with pytest.raises(rt.Refused, match='words_outside_audio'):
        rt.unit_words(ledger, bytes(16000 * 2 * 10), 10.0, 1.0, call=bad)


def test_segments_land_on_the_recording_clock_and_trim_past_finish():
    rec = recording('r1', ['a'])
    origin = T0.timestamp()
    unit = [
        {'text': '你好', 'timestamp': [5.0, 5.5], 'speaker': 'SPEAKER_00'},
        {'text': 'hello', 'timestamp': [6.0, 6.4], 'speaker': 'SPEAKER_00'},
        {'text': 'noise', 'timestamp': [200.0, 200.5], 'speaker': 'SPEAKER_01'},
    ]
    segments, dropped, kept = rt.segments_for('r1', rec, [(origin + 10.0, 150.0, unit, [(0.0, 150.0)])])
    assert dropped == 1 and kept == 0
    assert segments[0]['start'] == pytest.approx(15.0) and segments[-1]['end'] == pytest.approx(16.4)
    assert all(s['stt_provider'] == 'soniox' and s['is_user'] is False and s['person_id'] is None for s in segments)
    again, _, _ = rt.segments_for('r1', rec, [(origin + 10.0, 150.0, unit, [(0.0, 150.0)])])
    assert [s['id'] for s in again] == [s['id'] for s in segments]


def test_unit_before_the_recording_start_is_unproven():
    with pytest.raises(rt.Refused, match='clock_unproven'):
        rt.segments_for('r1', recording('r1', ['a']), [(T0.timestamp() - 60, 30.0, [], [(0.0, 30.0)])])


def test_zero_length_segment_is_covered_only_inside_audio():
    spans = [(0.0, 10.0), (10.0, 20.0)]
    assert rt._fully_covered(5.0, 5.0, spans) is True
    assert rt._fully_covered(25.0, 25.0, spans) is False
    assert rt._fully_covered(20.0, 20.0, spans) is False
    assert rt._fully_covered(5.0, 15.0, spans) is True and rt._fully_covered(5.0, 25.0, spans) is False


def test_stored_speech_without_retained_audio_is_kept():
    stored = [
        {'id': 'old-covered', 'text': 'redone', 'start': 12.0, 'end': 14.0, 'speaker': 'SPEAKER_00'},
        {'id': 'old-gap', 'text': 'no audio here', 'start': 80.0, 'end': 84.0, 'speaker': 'SPEAKER_01'},
    ]
    rec = recording('r1', ['a'], transcript_segments=stored)
    unit = [{'text': 'hello', 'timestamp': [1.0, 1.5], 'speaker': 'SPEAKER_00'}]
    segments, dropped, kept = rt.segments_for('r1', rec, [(T0.timestamp() + 10.0, 40.0, unit, [(0.0, 40.0)])])
    assert kept == 1 and dropped == 0
    assert [s['text'] for s in segments] == ['Hello', 'no audio here']
    assert segments[1]['id'] == 'old-gap' and segments[0]['stt_provider'] == 'soniox'
    # No retained audio at all keeps the stored transcript as it is.
    only, _, kept_all = rt.segments_for('r1', rec, [])
    assert kept_all == 2 and [s['id'] for s in only] == ['old-covered', 'old-gap']


def test_stored_segment_spanning_a_short_retained_audio_gap_is_kept():
    rec = recording(
        'r1',
        ['a'],
        transcript_segments=[
            {'id': 'old-gap-edge', 'text': 'speech across gap', 'start': 11.5, 'end': 12.5, 'speaker': 'SPEAKER_00'}
        ],
    )
    unit = [
        {'text': 'overlapping speech', 'timestamp': [2.3, 2.5], 'speaker': 'SPEAKER_00'},
        {'text': 'speech after the retained segment', 'timestamp': [2.5, 2.8], 'speaker': 'SPEAKER_00'},
    ]
    units = [(T0.timestamp() + 10.0, 10.0, unit, [(0.0, 1.8), (2.2, 10.0)])]

    segments, dropped, kept = rt.segments_for('r1', rec, units)

    assert dropped == 1 and kept == 1
    assert 'old-gap-edge' in {segment['id'] for segment in segments}
    transcribed = [segment for segment in segments if segment['id'] != 'old-gap-edge']
    assert len(transcribed) == 1 and transcribed[0]['start'] == pytest.approx(12.5)


# ------------------------------------------------------------------------------------------- ledger and gates


def test_ledger_is_private_locked_and_encrypted(codec, ledger_dir):
    ledger = rt.Ledger(ledger_dir, OWNER)
    ledger.store_result('k', [{'text': '秘密 secret'}])
    raw = (ledger_dir / 'results' / 'k.enc').read_text()
    assert '秘密' not in raw and 'secret' not in raw
    assert stat.S_IMODE(os.stat(ledger_dir / 'results' / 'k.enc').st_mode) == 0o600
    assert ledger.result('k') == [{'text': '秘密 secret'}]
    with pytest.raises(rt.Refused, match='ledger_locked'):
        rt.Ledger(ledger_dir, OWNER)


def test_ledger_refuses_open_modes_and_git(codec, tmp_path):
    loose = tmp_path / 'loose'
    loose.mkdir(mode=0o755)
    os.chmod(loose, 0o755)
    with pytest.raises(rt.Refused, match='ledger_mode'):
        rt.Ledger(loose, OWNER)
    repo = tmp_path / 'repo'
    (repo / '.git').mkdir(parents=True)
    (repo / 'ledger').mkdir(mode=0o700)
    with pytest.raises(rt.Refused, match='ledger_inside_git'):
        rt.Ledger(repo / 'ledger', OWNER)


def test_apply_gates(monkeypatch):
    args = SimpleNamespace(consent_ref='owner-request', allow_emulator=False)
    monkeypatch.delenv(rt.APPLY_ENV, raising=False)
    with pytest.raises(rt.Refused, match='apply_not_authorized'):
        rt.apply_gates(args)
    monkeypatch.setenv(rt.APPLY_ENV, rt.OPERATION)
    monkeypatch.setenv('GCP_AGENT_TIER', 'ro-prod')
    with pytest.raises(rt.Refused, match='apply_tier'):
        rt.apply_gates(args)
    monkeypatch.setenv('GCP_AGENT_TIER', 'prod-operator')
    monkeypatch.setenv('FIRESTORE_EMULATOR_HOST', 'localhost:1')
    with pytest.raises(rt.Refused, match='apply_emulator'):
        rt.apply_gates(args)
    monkeypatch.delenv('FIRESTORE_EMULATOR_HOST')
    rt.apply_gates(args)


def test_window_refuses_recent_and_long_ranges():
    now = datetime.now(timezone.utc)
    recent = SimpleNamespace(since=(now - timedelta(hours=1)).isoformat(), until=now.isoformat())
    with pytest.raises(rt.Refused, match='window_too_recent'):
        rt.window(recent)
    long = SimpleNamespace(since='2026-01-01T00:00:00Z', until='2026-03-01T00:00:00Z')
    with pytest.raises(rt.Refused, match='window_too_long'):
        rt.window(long)


def test_owner_file_must_be_private(tmp_path):
    path = tmp_path / 'owner'
    path.write_text(OWNER)
    os.chmod(path, 0o644)
    with pytest.raises(rt.Refused, match='owner_file_mode'):
        rt.read_private(path, 'owner')
    os.chmod(path, 0o600)
    assert rt.read_private(path, 'owner') == OWNER


# ------------------------------------------------------------------------------------------- write and undo


class Store(StrictFirestore):
    """Strict Firestore with explicit synthetic update times and server-side delete transforms."""

    def __init__(self):
        super().__init__()
        self.revisions = {}

    @property
    def docs(self):
        return {path[-1]: row for path, row in self.rows.items() if path[:3] == ('users', OWNER, 'conversations')}

    def put(self, key, data):
        self.rows[('users', OWNER, 'conversations', key)] = deepcopy(data)
        self.revisions[key] = self.revisions.get(key, 0) + 1

    def run(self, operation):
        from google.cloud import firestore

        transaction = self.transaction()
        result = operation(transaction)
        for path, patch in transaction.updates:
            for field, value in patch.items():
                if value is firestore.DELETE_FIELD:
                    self.rows[path].pop(field, None)
            self.revisions[path[-1]] = self.revisions.get(path[-1], 0) + 1
        return result


@pytest.fixture
def store(codec, monkeypatch):
    db = Store()
    original_get = StrictFirestoreDocument.get

    def get(ref, *args, **kwargs):
        # Keep the fixture's transaction checks; only add this test's revision fence metadata.
        snapshot = original_get(ref, *args, **kwargs)
        if ref._database is db and ref.path[:3] == ('users', OWNER, 'conversations'):
            snapshot.update_time = db.revisions.get(ref.id)
        return snapshot

    monkeypatch.setattr(StrictFirestoreDocument, 'get', get)
    monkeypatch.setattr(rt, 'authority', lambda *a, **k: 7)
    monkeypatch.setattr(rt, 'account_deletion_blocks_user_work', lambda uid, **k: False)
    monkeypatch.setattr(
        rt, 'run_preloaded_transaction_with_contention_retry', lambda client, operation: client.run(operation)
    )
    return db


def stored(codec_module, segments, level='standard', **extra):
    from database import conversations

    encoded = conversations._prepare_conversation_for_write(  # pyright: ignore[reportPrivateUsage]
        {'transcript_segments': segments}, OWNER, level, allow_offload=False
    )
    return {
        'recording': True,
        'status': 'completed',
        'started_at': T0.isoformat(),
        'finished_at': (T0 + timedelta(seconds=60)).isoformat(),
        'data_protection_level': level,
        **encoded,
        **extra,
    }


def segment(sid, text):
    return {'id': sid, 'text': text, 'speaker': 'SPEAKER_00', 'start': 0.0, 'end': 1.0, 'is_user': False}


@pytest.mark.parametrize('level', ['standard', 'enhanced'])
def test_replace_source_then_undo_round_trips(store, ledger_dir, level, monkeypatch):
    monkeypatch.setattr(rt, 'live_source_block', lambda raw: None)
    old = [segment('old', 'english sounding nonsense')]
    new = [segment('new', '我们 tomorrow 去')]
    store.put(
        'r1',
        stored(
            None,
            old,
            level,
            speaker_resolution={'speakers': []},
            speaker_match_scores=[{'score': 0.9}],
            sync_content_revision=3,
        ),
    )
    ledger = rt.Ledger(ledger_dir, OWNER)
    rt.replace_source(store, OWNER, 'r1', store.revisions['r1'], new, 7, ledger)
    after = store.docs['r1']
    assert rt.stored_segments(OWNER, after)[0]['text'] == '我们 tomorrow 去'
    assert 'speaker_resolution' not in after and 'speaker_match_scores' not in after
    assert after['sync_content_revision'] == 4
    if level == 'enhanced':
        assert '我们' not in json.dumps(after, default=str)
    intents, committed, _ = ledger.wal()
    assert committed == ['r1']
    rt.restore(store, OWNER, intents['r1'])
    back = store.docs['r1']
    assert rt.stored_segments(OWNER, back)[0]['text'] == 'english sounding nonsense'
    assert back['speaker_resolution'] == {'speakers': []}
    assert back['speaker_match_scores'] == [{'score': 0.9}] and back['sync_content_revision'] == 3


def test_undo_does_not_restore_a_revoked_recurring_voice(store, ledger_dir, monkeypatch):
    monkeypatch.setattr(rt, 'live_source_block', lambda raw: None)
    monkeypatch.setattr(recurring_voices, 'active_ids', lambda transaction, user: set())
    old = segment('old', 'owner-linked speech')
    old['recurring_voice_id'] = 'revoked-voice'
    store.put('r1', stored(None, [old]))
    ledger = rt.Ledger(ledger_dir, OWNER)

    rt.replace_source(store, OWNER, 'r1', store.revisions['r1'], [segment('new', 'replacement speech')], 7, ledger)
    entry = ledger.wal()[0]['r1']
    assert entry['segments'][0]['recurring_voice_id'] == 'revoked-voice'

    rt.restore(store, OWNER, entry)

    restored = rt.stored_segments(OWNER, store.docs['r1'])
    assert restored[0]['text'] == 'owner-linked speech'
    assert 'recurring_voice_id' not in restored[0]


def test_replace_source_refuses_a_moved_revision(store, ledger_dir):
    store.put('r1', stored(None, [segment('old', 'x')]))
    with pytest.raises(rt.Refused, match='source_changed'):
        rt.replace_source(store, OWNER, 'r1', store.revisions['r1'] - 1, [], 7, rt.Ledger(ledger_dir, OWNER))


def test_undo_refuses_a_source_changed_after_apply(store, ledger_dir, monkeypatch):
    monkeypatch.setattr(rt, 'live_source_block', lambda raw: None)
    store.put('r1', stored(None, [segment('old', 'x')]))
    ledger = rt.Ledger(ledger_dir, OWNER)
    rt.replace_source(store, OWNER, 'r1', store.revisions['r1'], [segment('new', 'y')], 7, ledger)
    store.put('r1', stored(None, [segment('later', 'z')]))
    with pytest.raises(rt.Refused, match='undo_source_changed'):
        rt.restore(store, OWNER, ledger.wal()[0]['r1'])


def test_clear_row_then_undo_restores_edits(store, ledger_dir, monkeypatch):
    monkeypatch.setattr(rt, 'live_row_protection', lambda raw, **k: 'edited')
    monkeypatch.setattr(
        'database.conversations_v3.decode_row',
        lambda uid, snapshot: {'structured': {'title': 'T', 'overview': 'O', 'sections': [], 'action_items': [1]}},
    )
    raw = stored(
        None,
        [segment('s', 'old row speech')],
        v3_derived=True,
        user_title='Mine',
        title_locked=True,
        v3_notes_written=True,
        structured={'title': 'T', 'overview': 'O', 'sections': [], 'action_items': [1]},
    )
    raw.pop('recording')
    store.put('a', raw)
    ledger = rt.Ledger(ledger_dir, OWNER)
    rt.clear_row(store, OWNER, 'a', store.revisions['a'], 7, ledger, since=T0, until=T0)
    cleared = store.docs['a']
    assert rt.stored_segments(OWNER, cleared) == []
    assert 'user_title' not in cleared and cleared['title_locked'] is False
    rt.restore(store, OWNER, ledger.wal()[0]['a'])
    back = store.docs['a']
    assert rt.stored_segments(OWNER, back)[0]['text'] == 'old row speech'
    assert back['user_title'] == 'Mine' and back['title_locked'] is True


def test_undo_refuses_a_row_the_rederive_still_owns(store, ledger_dir, monkeypatch):
    monkeypatch.setattr(rt, 'live_row_protection', lambda raw, **k: None)
    monkeypatch.setattr('database.conversations_v3.decode_row', lambda uid, snapshot: {'structured': {}})
    raw = stored(None, [segment('s', 'x')], v3_derived=True)
    raw.pop('recording')
    store.put('a', raw)
    ledger = rt.Ledger(ledger_dir, OWNER)
    rt.clear_row(store, OWNER, 'a', store.revisions['a'], 7, ledger, since=T0, until=T0)
    store.put('a', stored(None, [segment('rebuilt', 'new')], v3_derived=True))  # re-derive not undone yet
    with pytest.raises(rt.Refused, match='undo_row_changed'):
        rt.restore(store, OWNER, ledger.wal()[0]['a'])


def _cleared_row(store, ledger_dir, monkeypatch):
    monkeypatch.setattr(rt, 'live_row_protection', lambda raw, **k: None)
    raw = stored(
        None,
        [segment('s', 'x')],
        v3_derived=True,
        structured={'title': 'Stored title', 'overview': 'O', 'action_items': [{'description': 'old'}]},
    )
    raw.pop('recording')
    store.put('a', raw)
    ledger = rt.Ledger(ledger_dir, OWNER)
    rt.clear_row(store, OWNER, 'a', store.revisions['a'], 7, ledger, since=T0, until=T0)
    return ledger


def test_clear_row_saves_the_stored_structure_not_the_read_projection(store, ledger_dir, monkeypatch):
    monkeypatch.setattr('database.conversations_v3.decode_row', lambda *a, **k: pytest.fail('projected read'))
    ledger = _cleared_row(store, ledger_dir, monkeypatch)
    entry = ledger.wal()[0]['a']
    assert entry['structured']['title'] == 'Stored title' and entry['level'] == 'standard'
    assert store.docs['a']['structured']['action_items'] == []


def test_undo_refuses_tasks_added_after_apply(store, ledger_dir, monkeypatch):
    from database.conversations import ACTION_ITEMS_EDIT_REVISION

    ledger = _cleared_row(store, ledger_dir, monkeypatch)
    data = dict(store.docs['a'])
    data['structured'] = {**data['structured'], 'action_items': [{'description': 'added later'}]}
    store.put('a', data)
    with pytest.raises(rt.Refused, match='undo_row_changed'):
        rt.restore(store, OWNER, ledger.wal()[0]['a'])
    store.put('a', {**data, 'structured': {**data['structured'], 'action_items': []}, ACTION_ITEMS_EDIT_REVISION: 1})
    with pytest.raises(rt.Refused, match='undo_row_changed'):
        rt.restore(store, OWNER, ledger.wal()[0]['a'])


def test_undo_refuses_a_protection_level_change(store, ledger_dir, monkeypatch):
    monkeypatch.setattr(rt, 'live_source_block', lambda raw: None)
    store.put('r1', stored(None, [segment('old', 'x')]))
    ledger = rt.Ledger(ledger_dir, OWNER)
    rt.replace_source(store, OWNER, 'r1', store.revisions['r1'], [segment('new', 'y')], 7, ledger)
    store.put('r1', {**store.docs['r1'], 'data_protection_level': 'enhanced'})
    with pytest.raises(rt.Refused, match='undo_protection_changed'):
        rt.restore(store, OWNER, ledger.wal()[0]['r1'])


def test_undo_refuses_during_account_deletion(store, ledger_dir, monkeypatch):
    ledger = _cleared_row(store, ledger_dir, monkeypatch)
    monkeypatch.setattr(rt, 'account_deletion_blocks_user_work', lambda uid, **k: True)
    with pytest.raises(rt.Refused, match='account_deletion'):
        rt.restore(store, OWNER, ledger.wal()[0]['a'])


# ------------------------------------------------------------------------------------------- audio assembly


def test_unit_pcm_places_refs_exactly_as_the_batch_manifest_reader(monkeypatch):
    import hashlib
    import io
    import wave

    from utils.batch_pipeline import source_audio

    sources = {'a': bytes(range(256)) * 8, 'b': bytes(reversed(range(256))) * 8}
    digests = {name: hashlib.sha256(pcm).hexdigest() for name, pcm in sources.items()}

    def read_reference(client, ref, uid, cid, allowed, key, **_kwargs):
        return sources[ref['path']]

    monkeypatch.setattr(rt, 'read_reference', read_reference)
    monkeypatch.setattr(rt, 'derived_audio_bucket', lambda: 'derived')
    refs = [
        {
            'path': 'a',
            'bucket': 'b1',
            'generation': 1,
            'pcm_sha256': digests['a'],
            'start_frame': 0,
            'offset_frame': 0,
            'frames': 300,
        },
        {
            'path': 'a',
            'bucket': 'b1',
            'generation': 1,
            'pcm_sha256': digests['a'],
            'start_frame': 400,
            'offset_frame': 500,
            'frames': 200,
        },
        {
            'path': 'b',
            'bucket': 'b1',
            'generation': 2,
            'pcm_sha256': digests['b'],
            'start_frame': 700,
            'offset_frame': 10,
            'frames': 100,
        },
    ]
    duration = 1000 / 16000
    ours = rt.unit_pcm(OWNER, 'r1', refs, duration, None, b'k', {})
    item = SimpleNamespace(owner_id=OWNER, conversation_id='r1', capture_at=1.0, duration_seconds=duration)
    body = (
        source_audio.MAGIC
        + json.dumps(
            {'owner_id': OWNER, 'conversation_id': 'r1', 'capture_at': 1.0, 'references': refs, 'context': {}}
        ).encode()
    )
    monkeypatch.setattr(source_audio, 'with_context', lambda wav, context: wav)
    wav = source_audio.materialize(body, item, lambda ref: sources[ref['path']])
    with wave.open(io.BytesIO(wav)) as reader:
        theirs = reader.readframes(reader.getnframes())
    assert ours == theirs


def test_unit_pcm_refuses_a_changed_source(monkeypatch):
    from utils.batch_pipeline import source_audio

    monkeypatch.setattr(rt, 'read_reference', lambda *a, **k: b'changed!')
    monkeypatch.setattr(rt, 'derived_audio_bucket', lambda: 'derived')
    ref = {
        'path': 'a',
        'bucket': 'b',
        'generation': 1,
        'pcm_sha256': '0' * 64,
        'start_frame': 0,
        'offset_frame': 0,
        'frames': 2,
    }
    with pytest.raises(rt.Refused, match='audio_digest_changed'):
        rt.unit_pcm(OWNER, 'r1', [ref], 4 / 16000, None, b'k', {})


# ------------------------------------------------------------------------------------------- apply orchestration


@pytest.fixture
def apply_env(codec, ledger_dir, monkeypatch):
    from contextlib import nullcontext

    from database import conversations_v3_backfill_runs as runs
    from database import conversations_v3_leases as leases
    from scripts import conversations_v3_backfill as backfill_cli
    from utils.conversations.v3 import backfill

    monkeypatch.setenv(rt.APPLY_ENV, rt.OPERATION)
    monkeypatch.setenv('GCP_AGENT_TIER', 'prod-operator')
    monkeypatch.delenv('FIRESTORE_EMULATOR_HOST', raising=False)
    monkeypatch.setenv('CONVERSATIONS_V3_BACKFILL', 'on')
    events, state, scopes = [], {'lease_free': True}, {}
    rows = {'a': row('a', ['r1'])}
    sources = {'r1': recording('r1', ['a'])}
    monkeypatch.setattr(rt, 'checked_plan', lambda args, uid, client: (T0, T0 + timedelta(hours=1), rows, sources))
    monkeypatch.setattr(rt, 'authority', lambda *a, **k: 7)

    def acquire(uid, key, **_k):
        events.append(('acquire', key))
        return 'tok' if state['lease_free'] else None

    monkeypatch.setattr(leases, 'acquire', acquire)
    monkeypatch.setattr(leases, 'release', lambda uid, key, token, **k: events.append(('release', key)))
    monkeypatch.setattr(leases, 'keepalive', lambda *a, **k: nullcontext())
    monkeypatch.setattr(leases, 'held', lambda *a, **k: False)
    monkeypatch.setattr(backfill_cli, 'active_runs', lambda uid: [])
    monkeypatch.setattr(
        backfill_cli,
        'plan_owner',
        lambda *a, **k: events.append(('plan_run',)) or scopes.update(plan=k['live_scope']) or ({}, [], {}),
    )
    monkeypatch.setattr(backfill_cli, 'code_sha', lambda: 'sha')
    monkeypatch.setattr(
        backfill,
        'create_run',
        lambda uid, **k: events.append(('create_run', k['mode'])) or scopes.update(run=k['live_scope']) or 'run-1',
    )
    monkeypatch.setattr(runs, 'get_run', lambda uid, run_id, **k: {'status': 'planned'})

    def replace(client, uid, rid, revision, segments, generation, ledger):
        events.append(('source', rid))
        ledger.intent({'id': rid, 'kind': 'recording', 'segments': [], 'raw': {}, 'wrote_sha256': rt.digest(segments)})
        ledger.committed(rid)

    monkeypatch.setattr(rt, 'replace_source', replace)
    monkeypatch.setattr(rt, 'clear_row', lambda client, uid, cid, *a, **k: events.append(('row', cid)))
    ledger = rt.Ledger(ledger_dir, OWNER)
    candidate_sha = ledger.write_candidate('plan', {'r1': {'segments': [], 'segments_sha256': rt.digest([])}})
    del ledger  # release the lock; apply opens its own
    import gc

    gc.collect()
    args = SimpleNamespace(
        approve_plan_sha256='plan',
        approve_candidate_sha256=candidate_sha,
        ledger=ledger_dir,
        consent_ref='owner-request',
    )
    return SimpleNamespace(args=args, events=events, state=state, scopes=scopes)


def test_apply_writes_inside_both_leases_then_plans_the_rederive(apply_env):
    assert rt.cmd_apply(apply_env.args, OWNER, None) == 0
    kinds = [e[0] for e in apply_env.events]
    assert kinds == ['acquire', 'acquire', 'source', 'row', 'release', 'release', 'plan_run', 'create_run']
    assert apply_env.events[-1] == ('create_run', 'rederive-live')
    scope = {'recording_ids': ['r1'], 'conversation_ids': ['a']}
    assert apply_env.scopes == {'plan': scope, 'run': scope}


def test_apply_refuses_a_held_lease_without_writing(apply_env):
    apply_env.state['lease_free'] = False
    with pytest.raises(rt.Refused, match='lease_held_backfill_builder'):
        rt.cmd_apply(apply_env.args, OWNER, None)
    assert not any(e[0] in ('source', 'row', 'create_run') for e in apply_env.events)


def test_apply_runs_once_per_ledger(apply_env):
    assert rt.cmd_apply(apply_env.args, OWNER, None) == 0
    import gc

    gc.collect()
    with pytest.raises(rt.Refused, match='ledger_already_applied'):
        rt.cmd_apply(apply_env.args, OWNER, None)


def test_apply_refuses_a_changed_candidate(apply_env):
    apply_env.args.approve_candidate_sha256 = '0' * 64
    with pytest.raises(rt.Refused, match='candidate_changed'):
        rt.cmd_apply(apply_env.args, OWNER, None)


def test_partial_apply_reports_ledger_undo_command(apply_env, monkeypatch):
    def refuse_row(client, uid, cid, *args, **kwargs):
        apply_env.events.append(('row', cid))
        raise rt.Refused('row_changed')

    monkeypatch.setattr(rt, 'clear_row', refuse_row)
    with pytest.raises(rt.Refused, match=r'row_changed written=1 of 2; run undo --apply'):
        rt.cmd_apply(apply_env.args, OWNER, None)
    assert ('source', 'r1') in apply_env.events
    assert not any(event[0] in ('plan_run', 'create_run') for event in apply_env.events)


def test_apply_refuses_an_unenforceable_scope_before_any_write(apply_env, monkeypatch):
    from utils.conversations.v3 import Conflict

    rows = {'a': row('a', ['r0'])}
    sources = {f'r{i}': recording(f'r{i}', ['a']) for i in range(257)}
    monkeypatch.setattr(rt, 'checked_plan', lambda args, uid, client: (T0, T0 + timedelta(hours=1), rows, sources))
    with pytest.raises(Conflict, match='rederive_live_scope'):
        rt.cmd_apply(apply_env.args, OWNER, None)
    assert not apply_env.events


@pytest.mark.parametrize(
    'extra,closed',
    [
        ({}, True),  # sealed long ago, audio closed both sides, nothing uploading
        ({'record_upload_sessions': {'s1': {}}}, False),
        ({'server_batch_audio_closed': False}, False),
        ({'record_audio_closed': False}, False),
        ({'record_sealed_at': None}, False),
        ({'record_sealed_at': 'yesterday'}, False),
    ],
)
def test_a_sealed_lane_recording_without_stamps_needs_full_closure(extra, closed):
    sealed = {
        'record_lane_owner': 'batch_live_v1',
        'record_projection_revision': 1,
        'record_sealed_at': T0.timestamp(),
        'record_audio_closed': True,
        'server_batch_audio_closed': True,
        'record_upload_sessions': {},
    }
    assert rt.record_lane_window_closed({**sealed, **extra}) is closed
    recent = {**sealed, 'record_sealed_at': datetime.now(timezone.utc).timestamp()}
    assert rt.record_lane_window_closed(recent) is False


def test_a_projected_record_lane_recording_is_redone():
    rec = recording(
        'r1',
        ['a'],
        record_lane_owner='batch_live_v1',
        record_projection_revision=3,
        home_transcription_pending_at=T0,  # its two-hour window closed long ago
    )
    _rows, sources, _counts = rt.select({'r1': rec}, {'a': row('a', ['r1'])})
    assert set(sources) == {'r1'}


def test_candidate_rechecks_the_source_before_every_paid_unit(store, ledger_dir, monkeypatch):
    """A source the owner changes (here: excludes a speaker) between units is never sent again."""
    monkeypatch.setattr(rt, 'live_source_block', lambda raw: None)
    monkeypatch.setattr(
        'database.conversations_v3.user_conversations',
        lambda client, uid: client.collection('users').document(uid).collection('conversations'),
    )
    store.put('r1', stored(None, [segment('old', 'x')]))
    source = {**recording('r1', ['a']), '_v3_revision': store.revisions['r1']}
    monkeypatch.setattr(
        rt, 'checked_plan', lambda *a: (T0, T0 + timedelta(hours=1), {'a': row('a', ['r1'])}, {'r1': source})
    )
    monkeypatch.setattr(rt, 'account_deletion_blocks_user_work', lambda uid, **k: False)
    monkeypatch.setattr(rt, 'derive_key', lambda uid: b'k' * 32)
    monkeypatch.setattr(rt, 'create_storage_client', lambda: None)
    sent = []

    def units(uid, rid, storage, key):
        yield T0.timestamp(), 10.0, bytes(16000 * 2 * 10), [(0.0, 10.0)]
        store.put('r1', {**store.docs['r1'], 'manual_speaker_assignments': {'speakers': []}})
        yield T0.timestamp() + 20, 10.0, bytes(16000 * 2 * 10) + b'\x01\x00', [(0.0, 10.0)]

    monkeypatch.setattr(rt, 'recording_units', units)

    def call(pcm, seconds):
        sent.append(seconds)
        return [], 'en'

    monkeypatch.setattr(rt, 'transcribe_unit', call)
    monkeypatch.setattr(rt.unit_words, '__defaults__', (call, None))
    args = SimpleNamespace(approve_plan_sha256='plan', ledger=ledger_dir, budget_usd=1.0)
    with pytest.raises(rt.Refused, match='source_changed'):
        rt.cmd_candidate(args, OWNER, store)
    assert len(sent) == 1
