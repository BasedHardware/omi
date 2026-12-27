"""Deletion, Finish and rebuild regressions through the builder with real transactional writes."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from uuid import NAMESPACE_URL, uuid5

import pytest

from database import conversations_v3_deleted_time as deleted_time
from database.conversation_disclosure import NO_SPEECH_TITLE
from database.conversation_tombstones import deletion_metadata
from tests.unit import test_conversations_v3_live_rederive as repair
from tests.unit.test_conversations_v3_deleted_time import (
    DELETED,
    MARKERS,
    OTHER,
    TRANSIENT,
    cards,
    checked,
    claimed,
    deleted,
    interval,
    lines,
    owed,
    recording,
    shown,
)
from tests.unit.test_conversations_v3_deleted_time import real  # noqa: F401 -- fixture
from tests.unit.test_conversations_v3_head_set_aside import budget_group, frozen, switched_on  # noqa: F401 -- fixtures
from tests.unit.test_conversations_v3_live_rederive import owner as repair_owner  # noqa: F401 -- fixture
from tests.unit.test_conversations_v3_size_quarantine import C, LEASE, lease, owner  # noqa: F401 -- fixtures
from tests.unit.test_conversations_v3_transactions import strict  # noqa: F401 -- fixture
from utils.conversations.v3 import metrics, service


def mark(rows, kind, start=0):
    cid = deleted(rows, start, start + 60)
    if kind == 'legacy':
        rows[MARKERS + cid].pop('finished_at')
        rows[MARKERS + cid].pop('v3_derived')
    if kind == 'merged':
        rows[MARKERS + cid]['has_merged_sources'] = True
    return cid


@pytest.mark.parametrize('kind', ['legacy', 'merged', 'complete'])
@pytest.mark.parametrize('offset', [-5, 5])
async def test_shifted_copy_stays_deleted(real, kind, offset):
    mark(real.rows, kind)
    recording(real.rows, 'copy', offset, [(0, DELETED), (30, DELETED)])
    original = deepcopy(real.rows[C + 'copy'])
    waiting = metrics.SET_ASIDE.labels('deleted_time', 'waiting')
    before, entered = lines('waiting'), waiting._value.get()
    await checked(real, 'copy')
    assert waiting._value.get() == entered + 1
    assert list(cards(real.rows)) == [('c',)] and not shown(real.rows, DELETED)
    saved = real.rows[C + 'copy']
    assert saved['transcript_segments'] == original['transcript_segments'] and not saved['claims']
    assert lines('waiting') == before + 2 and not TRANSIENT & saved.keys()


@pytest.mark.parametrize('kind', ['legacy', 'merged'])
@pytest.mark.parametrize('case', ['one', 'same-window', 'two-windows'])
async def test_unrelated_recording_is_delivered(real, kind, case):
    start = -3 * 3600
    mark(real.rows, kind, start)
    recording(real.rows, 'a', start, [(0, DELETED)], client_device_id='d1')
    if case == 'two-windows':
        mark(real.rows, kind, 2 * start)
        recording(real.rows, 'b', 2 * start, [(0, DELETED)], client_device_id='d2')
    if case == 'same-window':
        recording(real.rows, 'b', start, [(20, OTHER)], client_device_id='d2')
    # Both sources can wait in the first save. No backoff ladder, no 64-pass escape hatch.
    assert await real.run(1) == ['committed']
    assert not real.refusals and not real.rows[LEASE].get('v3_blocked_count')
    assert list(cards(real.rows)) == [('c',)] and not shown(real.rows, DELETED) and not shown(real.rows, OTHER)
    assert owed(real.rows) == ({'a'} if case == 'one' else {'a', 'b'})
    assert all(real.rows[C + rid][deleted_time.WAIT_UNTIL] for rid in owed(real.rows))
    assert not service.has_pending('u')


@pytest.mark.parametrize('mode', ['live', 'derive', 'rederive'])
@pytest.mark.parametrize('kind', ['absent', 'legacy', 'merged', 'complete'])
async def test_operator_rebuild_respects_deletion(strict, repair_owner, kind, mode, monkeypatch):
    cid = str(uuid5(NAMESPACE_URL, f'v3:{repair.UID}:{repair.AT.isoformat()}'))
    end = repair.AT + timedelta(seconds=60)
    if kind != 'absent':
        row = dict(created_at=repair.AT, started_at=repair.AT, finished_at=end, v3_derived=True)
        marker = deletion_metadata(cid, row, end)
        if kind == 'legacy':
            del marker['finished_at'], marker['v3_derived']
        if kind == 'merged':
            marker['has_merged_sources'] = True
        strict.rows[('users', repair.UID, 'deleted_conversations', cid)] = marker
        monkeypatch.setattr(service.models, 'outline', lambda *a: pytest.fail('deleted text reached outline'))
    src = repair.source('copy', repair.AT + timedelta(seconds=5), seconds=30)
    src['transcript_segments'][0]['text'] = DELETED
    if mode == 'derive':
        src.pop('recording')
    if mode == 'rederive':
        src['v3_backfill_run'] = repair.RUN
    repair_owner(src)
    before = repair.conversations(strict)
    report = {}
    outcome = await service.reconcile(
        repair.UID,
        derive=True,
        live=mode == 'live',
        rederive=mode == 'rederive',
        since=repair.SINCE,
        until=repair.UNTIL,
        run_id=repair.RUN,
        report=report,
    )
    rebuilt = [row for row in repair.conversations(strict).values() if row.get('v3_derived')]
    if kind == 'absent':
        assert outcome == 'committed' and len(rebuilt) == 1 and DELETED in repr(rebuilt)
    else:
        assert outcome == 'blocked' and report['blocked_reason'] == 'target_deleted'
        assert not rebuilt and repair.conversations(strict) == before and not repair.priors(strict, repair.RUN)


@pytest.mark.parametrize('offset', [5, 100, 1200])
@pytest.mark.parametrize('finish', [False, True])
async def test_distinct_speech_on_another_device_survives(real, offset, finish):
    cid = deleted(real.rows, end=250)
    recording(
        real.rows, 'a', 0, [(0, DELETED), (240, DELETED)], deleted_spans=[interval(cid, 0, 250)], client_device_id='d1'
    )
    recording(real.rows, 'b', offset, [(0, OTHER)], v3_manual_end=finish, client_device_id='d2')
    before = deepcopy(real.rows[C + 'b'])
    if offset < 250:
        # A different device and a different transcript do not prove the deleted card never held this line.
        await checked(real, 'b')
        assert not shown(real.rows, OTHER) and not shown(real.rows, NO_SPEECH_TITLE)
        assert not claimed(real.rows, 'b')
        assert real.rows[C + 'b']['transcript_segments'] == before['transcript_segments']
        assert real.rows[C + 'b']['v3_manual_end'] is finish
        # Once the marker is no longer present, the original pending recording is still recoverable.
        del real.rows[MARKERS + cid]
    await checked(real)
    row = cards(real.rows)[('b',)]
    assert OTHER in repr(row['transcript_segments']) and bool(row.get('manual_end')) == finish
    assert not real.rows[C + 'b'].get(deleted_time.WAIT_UNTIL) and not shown(real.rows, DELETED)


@pytest.mark.parametrize('kind', ['legacy', 'merged', 'complete'])
async def test_a_cut_with_matching_words_resolves_the_wait_without_a_new_card(real, kind):
    cid = mark(real.rows, kind)
    recording(real.rows, 'copy', 5, [(0, DELETED)])
    before = lines('inside')
    await checked(real, 'copy')
    assert lines('inside') == before
    recording(real.rows, 'original', 0, [(0, DELETED)], deleted_spans=[interval(cid, 0, 60)])
    await checked(real)
    assert list(cards(real.rows)) == [('c',)] and not shown(real.rows, DELETED)
    assert lines('inside') == before + 1
    assert not real.rows[C + 'copy'].get(deleted_time.WAIT_UNTIL)


@pytest.mark.parametrize('settle', ['*', ''])
async def test_more_than_a_page_of_waiting_sources_does_not_requeue_the_owner_or_hide_new_work(
    real, monkeypatch, settle
):
    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_OLDER_OWNERS', settle)
    mark(real.rows, 'legacy')
    ids = [f'a{i}' for i in range(40)]
    for rid in ids:
        recording(real.rows, rid, 5, [(0, DELETED)])
    await checked(real, *ids)
    assert list(cards(real.rows)) == [('c',)] and not real.wakes
    due = min(real.rows[C + rid][deleted_time.WAIT_UNTIL] for rid in ids)
    assert service.has_pending('u', now=due)
    recording(real.rows, 'z', 7200, [(0, OTHER)])
    assert service.has_pending('u')
    await checked(real, *ids)
    assert OTHER in repr(cards(real.rows)[('z',)]) and not shown(real.rows, DELETED)


async def test_an_expired_wait_alone_never_authorizes_publication_or_an_audio_purge(real):
    mark(real.rows, 'legacy')
    recording(real.rows, 'a', 5, [(0, DELETED)], deleted_spans=[interval('other', 100, 120)])
    before = lines('waiting')
    await checked(real, 'a')
    row = real.rows[C + 'a']
    row[deleted_time.WAIT_UNTIL] = row['v3_pending_since'] = datetime.now(timezone.utc) - timedelta(hours=1)
    assert service.has_pending('u')
    await checked(real, 'a')
    assert not shown(real.rows, DELETED) and lines('waiting') == before + 1
    assert not row['v3_audio_purge_pending']


async def test_a_delete_under_a_different_id_between_load_and_save_forces_a_fresh_plan(real):
    recording(real.rows, 'copy', 5, [(0, DELETED)])
    real.before_commit = lambda: deleted(real.rows, 0, 60)
    assert await real.run(1) == ['raced']
    assert real.refusals == ['source_changed'] and 'copy' in owed(real.rows) and not shown(real.rows, DELETED)
    real.refusals.clear()
    await checked(real, 'copy')
    assert list(cards(real.rows)) == [('c',)] and not shown(real.rows, DELETED)


@pytest.mark.parametrize('missing', ['decode', 'empty'])
async def test_a_failed_read_never_clears_the_wait_or_declares_silence(real, monkeypatch, missing):
    mark(real.rows, 'legacy')
    recording(real.rows, 'copy', 5, [(0, DELETED)], v3_manual_end=True)
    await checked(real, 'copy')
    before = lines('waiting')
    decode = service.store.decode_row

    def unavailable(uid, snap):
        if snap.id != 'copy':
            return decode(uid, snap)
        if missing == 'decode':
            raise ValueError('synthetic decode failure')
        return {**decode(uid, snap), 'transcript_segments': []}

    monkeypatch.setattr(service.store, 'decode_row', unavailable)
    await checked(real, 'copy')
    assert not shown(real.rows, NO_SPEECH_TITLE) and not shown(real.rows, DELETED)
    assert lines('waiting') == before and not claimed(real.rows, 'copy')


@pytest.mark.parametrize('original, copy', [('yes', 'yes'), (DELETED, DELETED + ' tomorrow'), (DELETED, OTHER)])
async def test_a_short_or_different_line_never_proves_a_copy(real, original, copy):
    cid = mark(real.rows, 'legacy')
    recording(real.rows, 'cut', 0, [(0, original)], deleted_spans=[interval(cid, 0, 60)])
    recording(real.rows, 'copy', 5, [(0, copy)])
    await checked(real, 'copy')
    assert list(cards(real.rows)) == [('c',)] and not claimed(real.rows, 'copy')
    assert real.rows[C + 'copy']['transcript_segments'][0]['text'] == copy
