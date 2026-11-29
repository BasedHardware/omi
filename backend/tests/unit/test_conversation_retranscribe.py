"""Operator re-transcription: selection closure, paid-once slices, clocks, ledger and the write/undo codec.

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
        **extra,
    }


def row(cid, sources, protected=None, **extra):
    stored = {'id': cid, 'v3_recording_ids': list(sources), '_v3_revision': 'w1', **extra}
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
    'field', ['starred', 'has_transcript_corrections', 'photos', 'folder_user_set', 'excluded_speakers']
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
        ({'data_protection_level': 'e2ee'}, 'protection_level'),
        ({'record_lane_owner': 'x'}, 'locked'),
        ({'finished_at': T0 + timedelta(hours=3)}, 'too_long'),
    ],
)
def test_source_refusals(extra, reason):
    _rows, sources, counts = rt.select({'r1': recording('r1', ['a'], **extra)}, {'a': row('a', ['r1'])})
    assert not sources and counts['recordings_kept_' + reason] == 1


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


def test_slices_overlap_and_cover():
    parts = rt.slices(650.0)
    assert parts == [(0.0, 300.0), (297.0, 597.0), (594.0, 650.0)]
    assert rt.slices(40.0) == [(0.0, 40.0)]


def test_merge_slices_splits_each_overlap_once():
    word = lambda text, a, b: {'text': text, 'timestamp': [a, b], 'speaker': 'SPEAKER_00'}  # noqa: E731
    parts = [
        ((0.0, 300.0), [word('a', 10, 11), word('edge', 297.5, 298.0), word('late', 299.0, 299.5)]),
        ((297.0, 597.0), [word('edge', 0.5, 1.0), word('late', 2.0, 2.5), word('b', 50, 51)]),
    ]
    merged = rt.merge_slices(parts)
    assert [w['text'] for w in merged] == ['a', 'edge', 'late', 'b']
    assert merged[2]['timestamp'] == [299.0, 299.5] and merged[3]['timestamp'] == [347.0, 348.0]


def test_unit_words_paid_once_per_slice(codec, ledger_dir):
    ledger = rt.Ledger(ledger_dir, OWNER)
    calls = []

    def call(pcm, seconds):
        calls.append(seconds)
        return [{'text': 'hi', 'timestamp': [10.0, 10.5], 'speaker': 'SPEAKER_00'}], 'en'

    pcm = bytes(int(320 * 16000) * 2)
    words, paid = rt.unit_words(ledger, pcm, 320.0, 1.0, call=call)
    assert paid == 2 and len(calls) == 2 and len(words) == 2
    words_again, paid_again = rt.unit_words(ledger, pcm, 320.0, 1.0, call=call)
    assert paid_again == 0 and len(calls) == 2 and words_again == words
    assert ledger.spent_usd() == pytest.approx(rt.USD_PER_AUDIO_HOUR * (300 + 23) / 3600, rel=1e-3)


def test_claim_without_result_is_never_paid_again(codec, ledger_dir):
    ledger = rt.Ledger(ledger_dir, OWNER)

    def crash(pcm, seconds):
        raise RuntimeError('provider timeout after submit')

    pcm = bytes(16000 * 2 * 10)
    with pytest.raises(RuntimeError):
        rt.unit_words(ledger, pcm, 10.0, 1.0, call=crash)
    with pytest.raises(rt.Refused, match='paid_attempt_unproven'):
        rt.unit_words(ledger, pcm, 10.0, 1.0, call=lambda *a: pytest.fail('paid twice'))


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
    segments, dropped = rt.segments_for('r1', rec, [(origin + 10.0, unit)])
    assert dropped == 1
    assert segments[0]['start'] == pytest.approx(15.0) and segments[-1]['end'] == pytest.approx(16.4)
    assert all(s['stt_provider'] == 'soniox' and s['is_user'] is False and s['person_id'] is None for s in segments)
    again, _ = rt.segments_for('r1', rec, [(origin + 10.0, unit)])
    assert [s['id'] for s in again] == [s['id'] for s in segments]


def test_unit_before_the_recording_start_is_unproven():
    with pytest.raises(rt.Refused, match='clock_unproven'):
        rt.segments_for('r1', recording('r1', ['a']), [(T0.timestamp() - 60, [])])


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


class Doc:
    def __init__(self, store, key):
        self.store, self.key = store, key

    @property
    def id(self):
        return self.key

    def get(self, transaction=None, **_kwargs):
        data = self.store.docs.get(self.key)
        return SimpleNamespace(
            exists=data is not None,
            id=self.key,
            update_time=self.store.revisions.get(self.key),
            to_dict=lambda: deepcopy(data) if data is not None else None,
        )


class Store:
    """Documents with an update time; a transaction update replaces fields and bumps the time."""

    def __init__(self):
        self.docs, self.revisions = {}, {}

    def collection(self, _name):
        return self

    def document(self, key):
        return Doc(self, key) if key != OWNER else self

    def put(self, key, data):
        self.docs[key] = data
        self.revisions[key] = self.revisions.get(key, 0) + 1

    def update(self, ref, patch):
        from google.cloud import firestore

        data = dict(self.docs[ref.key])
        for field, value in patch.items():
            if value is firestore.DELETE_FIELD:
                data.pop(field, None)
            else:
                data[field] = value
        self.put(ref.key, data)


@pytest.fixture
def store(codec, monkeypatch):
    db = Store()
    monkeypatch.setattr(rt, 'authority', lambda *a, **k: 7)
    monkeypatch.setattr(
        'database.transcript_pointer.run_preloaded_transaction_with_contention_retry',
        lambda client, operation: operation(SimpleNamespace(update=db.update)),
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
    monkeypatch.setattr('database.conversations_v3_rederive.live_source_block', lambda raw: None)
    old = [segment('old', 'english sounding nonsense')]
    new = [segment('new', '我们 tomorrow 去')]
    store.put('r1', stored(None, old, level, manual_speaker_assignments='x', sync_content_revision=3))
    ledger = rt.Ledger(ledger_dir, OWNER)
    rt.replace_source(store, OWNER, 'r1', store.revisions['r1'], new, 7, ledger, since=T0, until=T0)
    after = store.docs['r1']
    assert rt.stored_segments(OWNER, after)[0]['text'] == '我们 tomorrow 去'
    assert 'manual_speaker_assignments' not in after and after['sync_content_revision'] == 4
    if level == 'enhanced':
        assert '我们' not in json.dumps(after, default=str)
    intents, committed, _ = ledger.wal()
    assert committed == ['r1']
    rt.restore(store, OWNER, intents['r1'])
    back = store.docs['r1']
    assert rt.stored_segments(OWNER, back)[0]['text'] == 'english sounding nonsense'
    assert back['manual_speaker_assignments'] == 'x' and back['sync_content_revision'] == 3


def test_replace_source_refuses_a_moved_revision(store, ledger_dir):
    store.put('r1', stored(None, [segment('old', 'x')]))
    with pytest.raises(rt.Refused, match='source_changed'):
        rt.replace_source(
            store, OWNER, 'r1', store.revisions['r1'] - 1, [], 7, rt.Ledger(ledger_dir, OWNER), since=T0, until=T0
        )


def test_undo_refuses_a_source_changed_after_apply(store, ledger_dir, monkeypatch):
    monkeypatch.setattr('database.conversations_v3_rederive.live_source_block', lambda raw: None)
    store.put('r1', stored(None, [segment('old', 'x')]))
    ledger = rt.Ledger(ledger_dir, OWNER)
    rt.replace_source(store, OWNER, 'r1', store.revisions['r1'], [segment('new', 'y')], 7, ledger, since=T0, until=T0)
    store.put('r1', stored(None, [segment('later', 'z')]))
    with pytest.raises(rt.Refused, match='undo_source_changed'):
        rt.restore(store, OWNER, ledger.wal()[0]['r1'])


def test_clear_row_then_undo_restores_edits(store, ledger_dir, monkeypatch):
    monkeypatch.setattr('database.conversations_v3_rederive.live_row_protection', lambda raw, **k: 'edited')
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
    monkeypatch.setattr('database.conversations_v3_rederive.live_row_protection', lambda raw, **k: None)
    monkeypatch.setattr('database.conversations_v3.decode_row', lambda uid, snapshot: {'structured': {}})
    raw = stored(None, [segment('s', 'x')], v3_derived=True)
    raw.pop('recording')
    store.put('a', raw)
    ledger = rt.Ledger(ledger_dir, OWNER)
    rt.clear_row(store, OWNER, 'a', store.revisions['a'], 7, ledger, since=T0, until=T0)
    store.put('a', stored(None, [segment('rebuilt', 'new')], v3_derived=True))  # re-derive not undone yet
    with pytest.raises(rt.Refused, match='undo_row_changed'):
        rt.restore(store, OWNER, ledger.wal()[0]['a'])
