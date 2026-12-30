"""The backfill of playable audio for Go Batch conversations published before it was saved automatically."""

from unittest.mock import Mock

from google.api_core.exceptions import ServiceUnavailable
import pytest

from utils.batch_pipeline import go_session_audio

UID = 'synthetic-owner'
SESSION = 'bss_' + 'a' * 64


def test_backfill_is_a_dry_run_unless_applied_and_survives_one_bad_session():
    from scripts.backfill_go_session_audio import run

    save_one = Mock(side_effect=[{'stored': 2, 'saved': 1}, ServiceUnavailable('later'), {'gone': 1}])
    rows = [{'uid': UID, 'session': SESSION}] * 3
    assert run(rows, save_one, apply=False) == {
        'sessions': 3,
        'stored': 2,
        'saved': 1,
        'gone': 1,
        'error_ServiceUnavailable': 1,
    }
    assert all(call.kwargs == {'dry_run': True} for call in save_one.call_args_list)


def test_backfill_apply_is_paced_and_stops_when_too_many_sessions_stay_owed_or_fail():
    from scripts import backfill_go_session_audio as backfill

    now, starts = [0.0], []

    def sleep(seconds):
        now[0] += seconds

    def save_one(_uid, _session, *, dry_run):
        starts.append(now[0])
        now[0] += 0.5
        if len(starts) % 3 == 0:
            raise ServiceUnavailable('later')
        return {'target_changed': 1} if len(starts) % 3 == 1 else {'saved': 1}

    rows = [{'uid': UID, 'session': SESSION}] * 1000
    options = {'owed': go_session_audio.OWED, 'sleep': sleep, 'clock': lambda: now[0]}
    totals = backfill.run(rows, save_one, apply=True, **options)
    assert totals['stopped'] == 1
    assert totals['target_changed'] + totals['error_ServiceUnavailable'] == backfill.STOP_AFTER_UNSAVED == 100
    assert totals['sessions'] == len(starts) == 150
    assert min(later - earlier for earlier, later in zip(starts, starts[1:])) >= 60 / backfill.APPLY_PER_MINUTE - 1e-6
    starts.clear()
    dry = backfill.run(rows, save_one, apply=False, **options)
    assert dry['sessions'] == 1000 and 'stopped' not in dry


def test_backfill_counts_sessions_and_chunks_without_touching_anything():
    from scripts.backfill_go_session_audio import count

    sizes = {'a': 2, 'b': 10, 'c': None}
    published = lambda uid, session: None if sizes[session] is None else ('c', [{}] * sizes[session])
    rows = [{'uid': UID, 'session': name} for name in sizes]
    assert count(rows, published) == {
        'mode': 'count',
        'sessions': 3,
        'sessions_gone': 1,
        'chunks': 12,
        'chunks_per_session_max': 10,
        'chunks_per_session_mean': 6.0,
        'chunks_per_session_p90': 2,
        'estimated_firestore_reads': 2 * 20 + 12 * 5,
    }


def test_apply_refuses_while_a_piece_without_a_copy_is_unexplained():
    from scripts.backfill_go_session_audio import unexplained

    dry = {'mode': 'dry_run', 'sessions': 5, 'no_retained_text': 2, 'conflict': 1}
    assert unexplained(dry, 0) == 3 and unexplained(dry, 2) == 1 and unexplained(dry, 3) == 0
    assert unexplained({'mode': 'dry_run', 'sessions': 5}, 0) == 0
    for report in (None, {}, {'mode': 'apply', 'no_retained_text': 0}):
        with pytest.raises(SystemExit):
            unexplained(report, 0)
