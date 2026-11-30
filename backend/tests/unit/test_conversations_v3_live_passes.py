"""Live builder passes: one sit-down stays one card while its speech arrives (pass after pass).

Each test runs the real ``service.reconcile`` and ``commit_projection`` against the strict Firestore
fixture, feeding every pass the rows and claims the previous pass committed. The source loader is
replaced by a full read of the fixture (recordings plus every derived row), so these pin the timing,
cap and preservation paths, not the loader's query plan.
"""

from collections import Counter
from copy import deepcopy
import base64
from datetime import datetime, timedelta, timezone
import json
import random
import zlib
from types import SimpleNamespace

from google.api_core.exceptions import InvalidArgument
import pytest

from database import conversations_v3 as store
from database.conversations import _prepare_conversation_for_write as REAL_PREPARE  # before any fixture stubs it
from database.account_deletion_marker import ACCOUNT_DELETION_COLLECTION
from utils.conversations.v3 import metrics, policy, service
from utils.home_feed.projection import reveal_display
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestoreTransaction
from tests.unit.test_conversations_v3_claim_growth import strict, owners_import, path, UID  # noqa: F401
from tests.unit.test_conversations_v3_review import MemoryQuery
from tests.unit.test_conversations_v3_size_quarantine import Rows

T0 = datetime(2026, 11, 18, 10, 0, tzinfo=timezone.utc)
LOCK_ENV = ('CONVERSATIONS_V3_SILENCE_GAP_SECONDS', 'CONVERSATIONS_V3_LOCK_SECONDS')


@pytest.fixture(autouse=True)
def disable_live_title_unless_test_opts_in(monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_LIVE_TITLE', 'off')


def speech(count, step=30.0):
    return [
        {'id': f's{i}', 'text': 'word ' * 12, 'start': i * step, 'end': i * step + step - 2, 'is_user': True}
        for i in range(count)
    ]


def put_recording(strict, segments, *, status, landed):
    current = strict.rows.get(path('r'), {})
    strict.rows[path('r')] = {
        **current,
        'id': 'r',
        'recording': True,
        'source': 'omi',
        'status': status,
        'started_at': T0,
        'finished_at': T0 + timedelta(seconds=segments[-1]['end']),
        'data_protection_level': 'standard',
        'transcript_segments': segments,
        'claims': current.get('claims', []),
        'v3_pending': True,
        'v3_pending_since': current.get('v3_pending_since') or landed,
        'v3_speech_landed_at': landed,  # what the speech write stamps
    }


async def reconcile_at(strict, monkeypatch, now, outline_entries=None, derive_run=None, loader=None, **kwargs):
    """``loader`` replaces the default full read of the fixture (the stub for ``store.load``); ``kwargs`` go to
    ``reconcile`` (``on_open``, ``conversation_id``)."""
    for row in strict.rows.values():
        row['_test_revision'] = 1

    def load(uid, **kwargs):
        recordings = {
            p[3]: {**deepcopy(r), '_v3_revision': 1}
            for p, r in strict.rows.items()
            if len(p) == 4 and p[2] == 'conversations' and r.get('recording')
        }
        existing = {
            p[3]: {**deepcopy(r), '_v3_revision': 1}
            for p, r in strict.rows.items()
            # Tombstones load too: store.load reads every row a recording's claims name.
            if len(p) == 4 and p[2] == 'conversations' and r.get('v3_derived')
        }
        return recordings, existing, []

    def load_derive(uid, **kwargs):
        recordings, existing, cache = load(uid)
        recordings = {
            k: {**r, '_v3_derive': True, '_v3_backfill_run': derive_run, '_v3_backfill_prior': {}}
            for k, r in recordings.items()
        }
        return recordings, {k: r for k, r in existing.items() if r.get('v3_backfill_run') == derive_run}, cache

    async def blocking(pool, fn, *args, **kwargs):
        if fn is store.clear_terminal_pending:
            return store.leases.lease_ref(strict, args[0], 'builder').get().to_dict().get('v3_bounded_pending_limit')
        if fn is store.load:
            return (loader or load)(*args, **kwargs)
        if fn is store.load_derive:
            return load_derive(*args, **kwargs)
        if fn is store.adoptable:
            return {}
        return fn(*args, **kwargs)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now

    def outline(uid, messages):
        entries = outline_entries or [
            {'first_line': 1, 'kind': 'conversation', 'title': 'Talk', 'line': '', 'people': [], 'sections': []}
        ]
        return json.dumps({'conversations': entries})

    async def nothing(*args, **kwargs):
        return None

    monkeypatch.setattr(service, 'datetime', Clock)
    monkeypatch.setattr(store, 'datetime', Clock)
    monkeypatch.setattr(service, 'run_blocking', blocking)
    monkeypatch.setattr(service, 'drain_processing', nothing)
    monkeypatch.setattr(service, 'has_pending', lambda *args, **kwargs: False)
    monkeypatch.setattr(service, 'enqueue', lambda *args, **kwargs: None)
    monkeypatch.setattr(service.models, 'outline', outline)
    monkeypatch.setattr(service.visibility, 'hydrate_recognition', lambda uid, recordings, windows: None)
    monkeypatch.setattr(service.context, 'outline_sources', lambda *args: ({}, [], []))
    if derive_run:
        return await service.reconcile(
            UID, derive=True, since=T0 - timedelta(days=1), until=T0 + timedelta(days=1), run_id=derive_run
        )
    return await service.reconcile(UID, **kwargs)


def derived(strict):
    return sorted(
        (r for p, r in strict.rows.items() if len(p) == 4 and r.get('v3_derived') and not r.get('deleted')),
        key=lambda r: r['started_at'],
    )


def slivers(rows):
    return [r for r in rows if r['finished_at'] - r['started_at'] < timedelta(minutes=2)]


def timing(monkeypatch, gap, lock):
    monkeypatch.setenv(LOCK_ENV[0], str(gap))
    monkeypatch.setenv(LOCK_ENV[1], str(lock))


@pytest.mark.asyncio
async def test_post_commit_latency_metric_failure_keeps_reconcile_successful(strict, monkeypatch):
    put_recording(strict, speech(8), status='completed', landed=T0)
    committed_at_observe = []

    def fail_after_commit(*_args):
        committed_at_observe.append(bool(derived(strict)))
        raise OSError('metrics unavailable')

    monkeypatch.setattr(metrics.VISIBLE_LATENCY, 'observe', fail_after_commit)
    outcome = await reconcile_at(strict, monkeypatch, T0 + timedelta(minutes=30))

    assert committed_at_observe == [True]
    assert derived(strict)
    assert outcome == 'committed'


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('reason', 'outcome'),
    [('source_changed', 'raced'), ('multiple_open_conversations', 'blocked')],
)
async def test_conflict_outcome_survives_telemetry_failure_after_projection_commit(
    strict, monkeypatch, reason, outcome
):
    put_recording(strict, speech(8), status='completed', landed=T0)
    original_commit = service._commit

    def commit_then_conflict(*args, **kwargs):
        original_commit(*args, **kwargs)
        assert derived(strict)
        raise service.Conflict(reason)

    monkeypatch.setattr(service, '_commit', commit_then_conflict)

    def fail_metric(*_args, **_kwargs):
        raise OSError('metrics unavailable')

    if outcome == 'raced':
        monkeypatch.setattr(metrics.RECONCILES.labels('raced'), 'inc', fail_metric)
        monkeypatch.setattr(metrics.RACES.labels(reason), 'inc', fail_metric)
        monkeypatch.setattr(service.logger, 'info', fail_metric)
    else:
        monkeypatch.setattr(metrics.RECONCILES.labels('blocked'), 'inc', fail_metric)
        monkeypatch.setattr(metrics.BLOCKED.labels(reason), 'inc', fail_metric)
        monkeypatch.setattr(service.logger, 'warning', fail_metric)
        monkeypatch.setattr(service.store, 'record_blocked', lambda *_args, **_kwargs: None)

    assert await reconcile_at(strict, monkeypatch, T0 + timedelta(minutes=30)) == outcome
    assert derived(strict)


@pytest.mark.asyncio
async def test_live_recording_inside_the_lock_delay_keeps_one_open_card(strict, monkeypatch):
    # (a) A ten-minute recording arrives a minute at a time; its latest speech stays inside the lock delay.
    timing(monkeypatch, 900, 900)
    monkeypatch.setenv('CONVERSATIONS_V3_LIVE_TITLE', 'off')
    calls = []
    monkeypatch.setattr(service.models, 'live_title', lambda *args: calls.append(args))
    ids = set()
    for minute in range(1, 11):
        segments = speech(minute * 2)
        landed = T0 + timedelta(seconds=segments[-1]['end'] + 30)
        put_recording(strict, segments, status='in_progress', landed=landed)
        assert await reconcile_at(strict, monkeypatch, landed) == 'committed'
        rows = derived(strict)
        assert len(rows) == 1 and planner_open(rows[0]), [(r['started_at'], r['status']) for r in rows]
        ids.add(rows[0]['id'])
    assert len(ids) == 1
    assert calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize('gap', [300, 900])
@pytest.mark.parametrize('provider_fails', [False, True])
async def test_live_title_is_attempted_once_and_final_outline_wins(strict, monkeypatch, gap, provider_fails):
    timing(monkeypatch, gap, gap)
    monkeypatch.delenv('CONVERSATIONS_V3_LIVE_TITLE', raising=False)
    calls = []

    def live_title(uid, segments):
        calls.append(uid)
        assert derived(strict)[0]['status'] == 'in_progress'
        if provider_fails:
            raise TimeoutError()
        return 'Planning the fall release'

    monkeypatch.setattr(service.models, 'live_title', live_title)
    for count in (6, 7, 8):
        segments = speech(count)
        now = T0 + timedelta(seconds=segments[-1]['end'] + 1)
        put_recording(strict, segments, status='in_progress', landed=now)
        assert await reconcile_at(strict, monkeypatch, now) == 'committed'
        (row,) = derived(strict)
        assert row['status'] == 'in_progress' and not row['title_locked']
        assert len(calls) == int(count >= 7)
        expected = '' if count == 6 or provider_fails else 'Planning the fall release'
        assert row['structured']['title'] == expected
        if count == 7 and not provider_fails:
            assert reveal_display(UID, row['home_display'])['title'] == expected

    put_recording(strict, segments, status='completed', landed=now)
    assert await reconcile_at(strict, monkeypatch, now + timedelta(seconds=gap + 1)) == 'committed'
    (row,) = derived(strict)
    assert not planner_open(row)
    assert row['structured']['title'] == 'Talk'
    assert calls == [UID]


@pytest.mark.asyncio
async def test_live_title_telemetry_failure_after_projection_commit_keeps_successful_result(strict, monkeypatch):
    timing(monkeypatch, 300, 300)
    monkeypatch.delenv('CONVERSATIONS_V3_LIVE_TITLE', raising=False)
    segments = speech(8)
    now = T0 + timedelta(seconds=segments[-1]['end'] + 1)
    put_recording(strict, segments, status='in_progress', landed=now)

    def fail_provider(_uid, _segments):
        assert derived(strict)
        raise TimeoutError('synthetic title timeout')

    def fail_telemetry(*_args, **_kwargs):
        raise OSError('telemetry unavailable')

    monkeypatch.setattr(service.models, 'live_title', fail_provider)
    monkeypatch.setattr(service.logger, 'warning', fail_telemetry)
    monkeypatch.setattr(service, 'record_fallback', fail_telemetry)

    assert await reconcile_at(strict, monkeypatch, now) == 'committed'
    assert derived(strict)


@pytest.mark.parametrize(
    'exclusion',
    [
        {'data_protection_level': 'private'},
        {'data_protection_level': 'e2ee'},
        {'is_locked': True},
        {'backfilled': True},
        {'title_locked': True},
        {'home_content_invalidated': True},
        {'home_hidden': True},
    ],
)
def test_live_title_excludes_protected_or_hidden_rows(exclusion):
    row = {'v3_derived': True, 'status': 'in_progress', 'tile_state': 'live'}
    assert policy.live_title_candidate(row)
    assert not policy.live_title_candidate({**row, **exclusion})


@pytest.mark.parametrize('protection', ['private', 'e2ee'])
def test_live_title_claim_rechecks_current_privacy(strict, protection):
    cid = 'protected'
    row = {
        'v3_derived': True,
        'status': 'in_progress',
        'tile_state': 'live',
        'sync_content_revision': 1,
        'data_protection_level': protection,
    }
    strict.rows[path(cid)] = row
    token = store.leases.acquire(UID, 'builder', firestore_client=strict)
    assert token
    assert not store.write_live_title_preview(UID, token, cid, 1, firestore_client=strict)
    assert policy.LIVE_TITLE_STATE not in strict.rows[path(cid)]


@pytest.mark.parametrize('wipe_status', ['cancelled', 'billing_failed', 'pending'])
@pytest.mark.parametrize('title', [None, 'Preview'])
def test_live_title_write_checks_transactional_deletion_marker(strict, wipe_status, title):
    cid = 'live'
    row = {
        'v3_derived': True,
        'status': 'in_progress',
        'tile_state': 'live',
        'sync_content_revision': 1,
    }
    if title:
        row[policy.LIVE_TITLE_STATE] = 'attempted'
    strict.rows[path(cid)] = deepcopy(row)
    strict.rows[(ACCOUNT_DELETION_COLLECTION, UID)] = {'wipe_status': wipe_status}
    token = store.leases.acquire(UID, 'builder', firestore_client=strict)

    written = store.write_live_title_preview(UID, token, cid, 1, title=title, firestore_client=strict)
    actual = strict.rows[path(cid)]
    if wipe_status == 'pending':
        assert not written
        assert actual == row
    elif title:
        assert written
        assert actual[policy.LIVE_TITLE_STATE] == 'published'
        assert actual['structured']['title'] == title
    else:
        assert written
        assert actual[policy.LIVE_TITLE_STATE] == 'attempted'


@pytest.mark.asyncio
async def test_live_title_skips_legacy_row_without_content_revision(monkeypatch):
    def unexpected_store_call(*args):
        pytest.fail('A row without a content revision must not claim a title attempt')

    monkeypatch.setattr(service, 'run_blocking', unexpected_store_call)
    await service._maybe_publish_live_title(UID, 'builder', 'token', {'id': 'legacy', 'transcript_segments': speech(8)})


def test_live_title_model_caps_multibyte_input_and_output(monkeypatch):
    class Model:
        def bind(self, **options):
            assert options == {'reasoning_effort': 'none', 'max_completion_tokens': 32}
            return self

        def invoke(self, messages):
            prompt, transcript = (message.encode('utf-8') for _, message in messages)
            assert len(prompt) + len(transcript) <= 1024 - 64
            assert transcript.decode('utf-8').startswith('秋')
            return SimpleNamespace(content=' 秋のリリース計画 ', response_metadata={'finish_reason': 'stop'})

    def gateway(lane, *, options, feature):
        assert lane == 'omi:auto:conversation-v3-live-title'
        assert options['max_retries'] == 0
        assert feature == 'conversation_v3_live_title'
        return Model()

    monkeypatch.setattr(service.models, 'get_or_create_omi_gateway_llm', gateway)
    assert service.models.live_title(UID, [{'text': '秋' * 1500}]) == '秋のリリース計画'


@pytest.mark.asyncio
async def test_live_title_does_not_overwrite_a_concurrent_user_rename(strict, monkeypatch):
    def live_title(uid, segments):
        (row,) = derived(strict)
        row['user_title'] = row['structured']['title'] = 'My own title'
        return 'Planning the fall release'

    monkeypatch.setenv('CONVERSATIONS_V3_LIVE_TITLE', 'on')
    monkeypatch.setattr(service.models, 'live_title', live_title)
    segments = speech(7)
    now = T0 + timedelta(seconds=segments[-1]['end'] + 1)
    put_recording(strict, segments, status='in_progress', landed=now)
    assert await reconcile_at(strict, monkeypatch, now) == 'committed'
    (row,) = derived(strict)
    assert row['structured']['title'] == 'My own title'


def planner_open(row):
    from utils.conversations.v3 import planner

    return planner.is_unlocked(row)


@pytest.mark.asyncio
@pytest.mark.parametrize('gap, lock', [(900, 900), (300, 300)])
async def test_offline_batches_of_old_speech_do_not_lock_on_arrival(strict, monkeypatch, gap, lock):
    # Offline sync lands the same ten minutes in three batches two hours later.
    # Both timings wait for more speech before committing the conversation.
    timing(monkeypatch, gap, lock)
    arrival = T0 + timedelta(hours=2)
    for batch, count in enumerate((7, 14, 20)):
        landed = arrival + timedelta(minutes=2 * batch)
        put_recording(strict, speech(count), status='in_progress' if count < 20 else 'completed', landed=landed)
        assert await reconcile_at(strict, monkeypatch, landed) == 'committed'
    rows = derived(strict)
    assert len(rows) == 1 and not slivers(rows), [(r['started_at'], r['finished_at'], r['status']) for r in rows]
    # Once the lock delay passes after the last landing, the card locks whole.
    assert await reconcile_at(strict, monkeypatch, arrival + timedelta(minutes=4, seconds=lock + 60)) == 'committed'
    rows = derived(strict)
    assert len(rows) == 1 and not planner_open(rows[0])


@pytest.mark.asyncio
@pytest.mark.parametrize('gap, lock', [(300, 300), (900, 3600)])
@pytest.mark.parametrize('switch', [None, 'off'])
async def test_live_window_cap_settles_prefix_and_preserves_successor(strict, monkeypatch, gap, lock, switch):
    timing(monkeypatch, gap, lock)
    key = 'CONVERSATIONS_V3_MAX_WINDOW_SECONDS'
    if switch is None:
        monkeypatch.delenv(key, raising=False)
    else:
        monkeypatch.setenv(key, switch)
    cut = T0 + timedelta(hours=3)
    cuts = service.metrics.WINDOW_CAP_CUTS
    initial_count = cuts._value.get()

    for count in (360, 362, 366):
        now = T0 + timedelta(seconds=count * 30)
        put_recording(strict, speech(count), status='in_progress', landed=now)
        assert await reconcile_at(strict, monkeypatch, now) == 'committed'
        rows = derived(strict)
        (live_row,) = [row for row in rows if row['status'] == 'in_progress']
        if count == 360:
            tail_id = live_row['id']
        elif switch is None:
            assert live_row['started_at'] == cut
            tail = next(row for row in rows if row['id'] == tail_id)
            assert not planner_open(tail)
            assert tail['v3_process_pending']
            assert not tail['manual_end']
            if count == 362:
                successor_id = live_row['id']
            else:
                assert live_row['id'] == successor_id
        else:
            assert live_row['id'] == tail_id

    assert cuts._value.get() == initial_count + (switch is None)


@pytest.mark.asyncio
@pytest.mark.parametrize('gap, lock', [(300, 300), (900, 900)])
async def test_cap_cut_survives_the_first_paid_outline(strict, monkeypatch, gap, lock):
    # (c) Two and a half hours of continuous talk crosses the two-hour cap under the initial one-entry
    # outline; the first paid outline then adds a section before the committed cut. The locked prefix
    # keeps its id and boundary, and no sliver card appears.
    timing(monkeypatch, gap, lock)
    segments = speech(300)  # 30 s apart: 2.5 h
    end = T0 + timedelta(seconds=segments[-1]['end'])
    put_recording(strict, segments, status='in_progress', landed=end + timedelta(seconds=30))
    assert await reconcile_at(strict, monkeypatch, end + timedelta(seconds=30)) == 'committed'
    first = derived(strict)
    assert len(first) == 2
    prefix = first[0]
    assert not planner_open(prefix)
    paid = [
        {
            'first_line': 1,
            'kind': 'conversation',
            'title': 'Long talk',
            'line': '',
            'people': [],
            'sections': [{'first_line': 190, 'title': 'Around ninety-five minutes'}],
        }
    ]
    put_recording(strict, segments, status='completed', landed=end + timedelta(seconds=30))
    later = end + timedelta(seconds=max(gap, lock) + 120)
    assert await reconcile_at(strict, monkeypatch, later, outline_entries=paid) == 'committed'
    rows = derived(strict)
    kept = next(r for r in rows if r['id'] == prefix['id'])
    assert (kept['started_at'], kept['finished_at']) == (prefix['started_at'], prefix['finished_at'])
    # Exactly the locked prefix and one card for the rest: nothing stranded between old and new cuts.
    assert len(rows) == 2 and not slivers(rows), [(r['started_at'], r['finished_at']) for r in rows]


@pytest.mark.asyncio
@pytest.mark.parametrize('gap', [300, 900])
async def test_cap_cut_ignores_a_section_a_later_outline_drops(strict, monkeypatch, gap):
    # A paid outline with a section at 95 minutes is in place when the stretch first crosses the cap;
    # a later outline (more speech) drops that section. The cut must not have followed the section, or
    # the lines between it and the later cut are stranded as their own card.
    timing(monkeypatch, gap, 3600)
    sectioned = [
        {
            'first_line': 1,
            'kind': 'conversation',
            'title': 'Long talk',
            'line': '',
            'people': [],
            'sections': [{'first_line': 190, 'title': 'Around ninety-five minutes'}],
        }
    ]
    segments = speech(300)
    end = T0 + timedelta(seconds=segments[-1]['end'])
    put_recording(strict, segments, status='in_progress', landed=end + timedelta(seconds=30))
    assert await reconcile_at(strict, monkeypatch, end + timedelta(seconds=gap + 30), sectioned) == 'committed'
    first = derived(strict)
    assert len(first) == 2
    prefix = first[0]
    more = speech(330)
    later_end = T0 + timedelta(seconds=more[-1]['end'])
    put_recording(strict, more, status='in_progress', landed=later_end + timedelta(seconds=30))
    assert await reconcile_at(strict, monkeypatch, later_end + timedelta(seconds=gap + 30)) == 'committed'
    rows = derived(strict)
    kept = next(r for r in rows if r['id'] == prefix['id'])
    assert (kept['started_at'], kept['finished_at']) == (prefix['started_at'], prefix['finished_at'])
    assert len(rows) == 2 and not slivers(rows), [(r['started_at'], r['finished_at']) for r in rows]


def test_mark_pending_leaves_the_landing_time_to_the_speech_write(strict):
    # The re-arm can run after a reconcile has already seen the speech, so it must not be the stamp.
    strict.rows[path('r')] = {'id': 'r', 'recording': True, 'v3_pending_since': T0}
    assert store.mark_pending(UID, 'r')
    row = strict.rows[path('r')]
    assert 'v3_speech_landed_at' not in row and row['v3_pending_since'] == T0 and row['v3_pending']


@pytest.mark.asyncio
async def test_old_speech_written_live_does_not_lock_before_the_rearm(strict, monkeypatch):
    # Offline speech two hours old lands through the transcript write. A reconcile runs after that
    # transaction commits and before changed() re-arms the row: the landing time must already be there.
    from database import conversations as db
    from utils.conversations.v3 import triggers

    timing(monkeypatch, 900, 900)
    first = speech(7)
    arrival = T0 + timedelta(hours=2)
    put_recording(strict, first, status='in_progress', landed=arrival)
    assert await reconcile_at(strict, monkeypatch, arrival) == 'committed'

    landed = arrival + timedelta(minutes=20)  # past the lock delay from the first batch

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return landed

    rearmed = []
    monkeypatch.setattr(db, 'get_firestore_client', lambda: strict)
    monkeypatch.setattr(db, 'datetime', Clock)
    monkeypatch.setattr(triggers, 'changed', lambda uid, cid: rearmed.append(cid))
    more = speech(14)
    assert db.update_conversation_segments(UID, 'r', more, finished_at=T0 + timedelta(seconds=more[-1]['end']))
    row = strict.rows[path('r')]
    assert row['v3_speech_landed_at'] == landed  # committed with the speech, before the re-arm
    assert rearmed == ['r']
    row['transcript_segments'] = db._decode_transcript_segments_strict(
        UID, row['transcript_segments'], row.get('transcript_segments_compressed', False)
    )
    row['transcript_segments_compressed'] = False

    assert await reconcile_at(strict, monkeypatch, landed + timedelta(seconds=30)) == 'committed'
    rows = derived(strict)
    assert len(rows) == 1 and planner_open(rows[0]), [(r['started_at'], r['status']) for r in rows]


def test_derive_ignores_the_landing_clock(monkeypatch):
    # Backfill derive plans at default timing whatever the live setting, so it never settles on landing.
    from config import conversations_v3 as cfg

    timing(monkeypatch, 900, 900)
    assert cfg.boundary_seconds(cohesion=True) == (900, 900)
    assert cfg.boundary_seconds(cohesion=False) == (cfg.DEFAULT_BOUNDARY_SECONDS,) * 2
    source = __import__('inspect').getsource(service.reconcile)
    assert 'boundary_seconds(cohesion=cohesion and not derive)' in source


def ownership(rows):
    owners = {}
    for row in rows:
        for segment in row.get('transcript_segments') or []:
            owners.setdefault(segment['id'], []).append(row['id'])
    return owners


def claim_spans(strict):
    return sorted((c['start'], c['end'], c['conversation_id']) for c in strict.rows[path('r')].get('claims') or [])


@pytest.mark.asyncio
@pytest.mark.parametrize('gap, lock', [(300, 300), (900, 900)])
async def test_overlapping_turns_at_the_cap_keep_one_owner_across_passes(strict, monkeypatch, gap, lock):
    # Turns at [0, 119), [118, 121) and [118.5, 119) minutes: the cap puts the first in the prefix and
    # the other two in the tail, whose claim is clipped to [119, 121). A retry must not hand the short
    # turn to the prefix too (its window and claim contain it), and claims must never overlap.
    timing(monkeypatch, gap, lock)
    minute = 60.0
    segments = [
        {'id': 'a', 'text': 'word ' * 400, 'start': 0.0, 'end': 119 * minute, 'is_user': True},
        {'id': 'b', 'text': 'word ' * 40, 'start': 118 * minute, 'end': 121 * minute, 'is_user': True},
        {'id': 'c', 'text': 'word ' * 5, 'start': 118.5 * minute, 'end': 119 * minute, 'is_user': True},
    ]
    end = T0 + timedelta(minutes=121)
    put_recording(strict, segments, status='in_progress', landed=end)
    seen = []
    for now in (
        end + timedelta(seconds=30),
        end + timedelta(seconds=60),
        end + timedelta(seconds=max(gap, lock) + 120),
    ):
        if len(seen) == 2:
            put_recording(strict, segments, status='completed', landed=end)
        assert await reconcile_at(strict, monkeypatch, now) == 'committed'
        rows = derived(strict)
        owners = ownership(rows)
        assert all(len(ids) == 1 for ids in owners.values()), owners
        spans = claim_spans(strict)
        assert all(left[1] <= right[0] for left, right in zip(spans, spans[1:])), spans
        seen.append({sid: ids[0] for sid, ids in owners.items()})
    assert seen[0] == seen[1] == seen[2], seen
    assert seen[0]['a'] != seen[0]['b'] == seen[0]['c']


def main_capped(lines, sections, committed=(), *, size_cap=False, **_cuts):
    # planner._capped before this change (main b301dc3): cut at the section nearest the middle.
    from utils.conversations.v3.planner import CAP

    end = max(line['end'] for line in lines)
    if end - lines[0]['start'] <= CAP:
        return [lines]
    middle = lines[0]['start'] + (end - lines[0]['start']) / 2
    candidates = [i for i in sections if 0 < i < len(lines)] or list(range(1, len(lines)))
    cut = min(candidates, key=lambda i: abs((lines[i]['start'] - middle).total_seconds()))
    return main_capped(lines[:cut], ()) + main_capped(lines[cut:], ())


def locked_state(strict, rows):
    claims = strict.rows[path('r')].get('claims') or []
    return {
        r['id']: (
            r['started_at'],
            r['finished_at'],
            sorted(s['id'] for s in r.get('transcript_segments') or []),
            sorted((c['start'], c['end']) for c in claims if c['conversation_id'] == r['id']),
        )
        for r in rows
        if not planner_open(r)
    }


@pytest.mark.asyncio
@pytest.mark.parametrize('gap, lock', [(300, 300), (900, 900)])
async def test_rows_cut_by_the_old_midpoint_cap_keep_their_cuts_after_upgrade(strict, monkeypatch, gap, lock):
    # Upgrade: main cut a 2.5 h live stretch at its middle and locked the prefix. The new code then
    # runs on the same owner as more speech lands. Locked rows keep boundaries, segments and claims;
    # only the live edge changes, and no segment or audio gets two owners.
    from utils.conversations.v3 import planner

    timing(monkeypatch, gap, lock)
    segments = speech(300)
    end = T0 + timedelta(seconds=segments[-1]['end'])
    put_recording(strict, segments, status='in_progress', landed=end + timedelta(seconds=30))
    with monkeypatch.context() as old:
        old.setattr(planner, '_capped', main_capped)
        assert await reconcile_at(strict, monkeypatch, end + timedelta(seconds=30)) == 'committed'
    before = locked_state(strict, derived(strict))
    assert len(before) == 1
    (prefix,) = before.values()
    assert timedelta(minutes=70) < prefix[1] - prefix[0] < timedelta(minutes=80)  # the old midpoint cut

    for count in (330, 360):
        more = speech(count)
        later = T0 + timedelta(seconds=more[-1]['end'])
        put_recording(strict, more, status='in_progress', landed=later + timedelta(seconds=30))
        assert await reconcile_at(strict, monkeypatch, later + timedelta(seconds=30)) == 'committed'
        rows = derived(strict)
        after = locked_state(strict, rows)
        assert {k: after[k] for k in before} == before
        owners = ownership(rows)
        assert sorted(owners) == sorted(s['id'] for s in more)
        assert all(len(ids) == 1 for ids in owners.values()), owners
        spans = claim_spans(strict)
        assert all(left[1] <= right[0] for left, right in zip(spans, spans[1:])), spans
        # The cap counts from the committed cut: the old tail (under two hours) stays one open card.
        assert len(rows) == 2 and planner_open(rows[1]), [(r['started_at'], r['finished_at']) for r in rows]


@pytest.mark.asyncio
async def test_resuming_a_backfill_run_cut_by_the_old_cap_keeps_its_rows(strict, monkeypatch):
    # A backfill run derived by main (middle cut) is resumed by the new code (a redelivered step, or
    # the operator's resume after a block). The committed rows keep boundaries, segments and claims.
    from utils.conversations.v3 import planner

    segments = speech(300)
    end = T0 + timedelta(seconds=segments[-1]['end'])
    put_recording(strict, segments, status='completed', landed=end)
    later = end + timedelta(hours=1)
    with monkeypatch.context() as old:
        old.setattr(planner, '_capped', main_capped)
        assert await reconcile_at(strict, monkeypatch, later, derive_run='run-1') == 'committed'
    rows = derived(strict)
    before = locked_state(strict, rows)
    assert len(before) == 2 and all(r.get('backfilled') for r in rows)
    assert await reconcile_at(strict, monkeypatch, later + timedelta(minutes=5), derive_run='run-1') == 'committed'
    rows = derived(strict)
    assert locked_state(strict, rows) == before
    assert all(len(ids) == 1 for ids in ownership(rows).values())
    spans = claim_spans(strict)
    assert all(left[1] <= right[0] for left, right in zip(spans, spans[1:])), spans


def overlapping_speech(count, step=30.0):
    # Every turn runs 10 s into the next one, so any cut between turns is straddled.
    return [
        {'id': f's{i}', 'text': 'word ' * 12, 'start': i * step, 'end': i * step + step + 10, 'is_user': True}
        for i in range(count)
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize('gap, lock', [(300, 300), (900, 900)])
async def test_an_old_cut_a_turn_straddles_still_holds_after_upgrade(strict, monkeypatch, gap, lock):
    # main cut at the middle; the open tail's first turn starts before the locked prefix's last turn
    # ends. The new code recognises the cut by what the prefix holds, not by a gap between turns, so
    # it never cuts into the old open tail (#25829 review).
    from utils.conversations.v3 import planner

    timing(monkeypatch, gap, lock)
    segments = overlapping_speech(300)
    end = T0 + timedelta(seconds=segments[-1]['end'])
    put_recording(strict, segments, status='in_progress', landed=end + timedelta(seconds=30))
    with monkeypatch.context() as old:
        old.setattr(planner, '_capped', main_capped)
        assert await reconcile_at(strict, monkeypatch, end + timedelta(seconds=30)) == 'committed'
    rows = derived(strict)
    before = locked_state(strict, rows)
    assert len(before) == 1 and len(rows) == 2
    tail = next(r for r in rows if planner_open(r))
    assert tail['started_at'] < next(iter(before.values()))[1]  # the straddle
    for count in (330, 360):
        more = overlapping_speech(count)
        later = T0 + timedelta(seconds=more[-1]['end'])
        put_recording(strict, more, status='in_progress', landed=later + timedelta(seconds=30))
        assert await reconcile_at(strict, monkeypatch, later + timedelta(seconds=30)) == 'committed'
        rows = derived(strict)
        after = locked_state(strict, rows)
        assert {k: after[k] for k in before} == before
        assert len(rows) == 2 and planner_open(rows[1]), [(r['started_at'], r['finished_at']) for r in rows]
        assert rows[1]['id'] == tail['id']
        assert all(len(ids) == 1 for ids in ownership(rows).values())


def test_a_full_write_that_changes_no_speech_keeps_the_landing_time(strict, monkeypatch):
    # A retried full-payload write must not refresh the landing time and extend the lock.
    from database import conversations as db
    from utils.conversations.v3 import triggers

    clock = {'now': T0 + timedelta(hours=2)}

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock['now']

    monkeypatch.setattr(db, 'get_firestore_client', lambda: strict)
    monkeypatch.setattr(db, 'datetime', Clock)
    monkeypatch.setattr(triggers, 'changed', lambda uid, cid: None)
    put_recording(strict, speech(3), status='in_progress', landed=T0)
    first = speech(5)
    assert db.update_conversation_segments(UID, 'r', deepcopy(first))
    stamped = strict.rows[path('r')]['v3_speech_landed_at']
    assert stamped == clock['now']
    clock['now'] += timedelta(minutes=10)
    assert db.update_conversation_segments(UID, 'r', deepcopy(first))  # same speech again
    assert strict.rows[path('r')]['v3_speech_landed_at'] == stamped
    first[-1]['text'] += 'more '
    assert db.update_conversation_segments(UID, 'r', deepcopy(first))
    assert strict.rows[path('r')]['v3_speech_landed_at'] == clock['now']


def boundaries_and_claims(strict, rows):
    claims = strict.rows[path('r')].get('claims') or []
    return {
        r['id']: (
            r['started_at'],
            r['finished_at'],
            sorted((c['start'], c['end']) for c in claims if c['conversation_id'] == r['id']),
        )
        for r in rows
        if not planner_open(r)
    }


def revised(segments, *indices):
    out = deepcopy(segments)
    for i in indices:
        out[i] = {**out[i], 'id': out[i]['id'] + '-rev', 'text': 'revised ' * 12}
    return out


@pytest.mark.asyncio
@pytest.mark.parametrize('gap, lock', [(300, 300), (900, 900)])
async def test_a_revised_held_turn_does_not_move_a_committed_cut(strict, monkeypatch, gap, lock):
    # A transcript revision gives a held turn a new id but keeps its audio inside the locked row's
    # claim. The cut must stay: revising the first held turn and an interior one keeps the locked
    # boundary, its claims and the open card's id (#25829 review).
    from utils.conversations.v3 import planner

    timing(monkeypatch, gap, lock)
    segments = speech(300)
    end = T0 + timedelta(seconds=segments[-1]['end'])
    put_recording(strict, segments, status='in_progress', landed=end + timedelta(seconds=30))
    with monkeypatch.context() as old:
        old.setattr(planner, '_capped', main_capped)
        assert await reconcile_at(strict, monkeypatch, end + timedelta(seconds=30)) == 'committed'
    rows = derived(strict)
    before = boundaries_and_claims(strict, rows)
    assert len(before) == 1 and len(rows) == 2
    tail = next(r for r in rows if planner_open(r))
    for count, indices in ((330, (0,)), (360, (0, 10))):
        more = revised(speech(count), *indices)
        later = T0 + timedelta(seconds=more[-1]['end'])
        put_recording(strict, more, status='in_progress', landed=later + timedelta(seconds=30))
        assert await reconcile_at(strict, monkeypatch, later + timedelta(seconds=30)) == 'committed'
        rows = derived(strict)
        assert boundaries_and_claims(strict, rows) == before
        assert len(rows) == 2 and rows[1]['id'] == tail['id'] and planner_open(rows[1]), [
            (r['started_at'], r['finished_at'], planner_open(r)) for r in rows
        ]
        owners = ownership(rows)
        assert all(len(ids) == 1 for ids in owners.values()), owners
        assert {owners[f's{i}-rev'][0] for i in indices} == set(before)
        spans = claim_spans(strict)
        assert all(left[1] <= right[0] for left, right in zip(spans, spans[1:])), spans


@pytest.mark.asyncio
@pytest.mark.parametrize('gap, lock', [(300, 300), (900, 900)])
async def test_an_open_tail_turn_inside_the_prefix_claim_stays_in_the_open_tail(strict, monkeypatch, gap, lock):
    # main cut [0, 119) min | [118.5, 119) + [118.7, 121) + more. The short turn is published in the open
    # tail, while its audio lies wholly inside the locked prefix's claim. The cap and the projection
    # use one owner rule (exact hold first, any row), so the cap does not finish that turn with the
    # prefix and leave a finished fragment beside the open tail (#25829 review).
    from utils.conversations.v3 import planner

    timing(monkeypatch, gap, lock)
    minute = 60.0

    def turns(extra):
        return [
            {'id': 'a', 'text': 'word ' * 400, 'start': 0.0, 'end': 119 * minute, 'is_user': True},
            {'id': 't', 'text': 'word ' * 5, 'start': 118.5 * minute, 'end': 119 * minute, 'is_user': True},
            {'id': 'b', 'text': 'word ' * 40, 'start': 118.7 * minute, 'end': 121 * minute, 'is_user': True},
            *(
                {
                    'id': f'd{i}',
                    'text': 'word ' * 12,
                    'start': (121 + i) * minute,
                    'end': (121.9 + i) * minute,
                    'is_user': True,
                }
                for i in range(extra)
            ),
        ]

    segments = turns(2)
    end = T0 + timedelta(seconds=segments[-1]['end'])
    put_recording(strict, segments, status='in_progress', landed=end + timedelta(seconds=30))
    with monkeypatch.context() as old:
        old.setattr(planner, '_capped', main_capped)
        assert await reconcile_at(strict, monkeypatch, end + timedelta(seconds=30)) == 'committed'
    rows = derived(strict)
    before = boundaries_and_claims(strict, rows)
    tail = next(r for r in rows if planner_open(r))
    assert len(rows) == 2 and ownership(rows)['t'] == [tail['id']]
    prefix_claims = next(iter(before.values()))[2]
    assert any(a <= T0 + timedelta(minutes=118.5) and T0 + timedelta(minutes=119) <= b for a, b in prefix_claims)
    for extra in (4, 8):
        more = turns(extra)
        later = T0 + timedelta(seconds=more[-1]['end'])
        put_recording(strict, more, status='in_progress', landed=later + timedelta(seconds=30))
        assert await reconcile_at(strict, monkeypatch, later + timedelta(seconds=30)) == 'committed'
        rows = derived(strict)
        assert boundaries_and_claims(strict, rows) == before
        assert len(rows) == 2 and rows[1]['id'] == tail['id'] and planner_open(rows[1]), [
            (r['started_at'], r['finished_at'], planner_open(r)) for r in rows
        ]
        owners = ownership(rows)
        assert all(len(ids) == 1 for ids in owners.values()), owners
        assert owners['t'] == [tail['id']]


def tombstone(segments, first, last, claims):
    start = T0 + timedelta(seconds=segments[first]['start'])
    end = T0 + timedelta(seconds=segments[last]['end'])
    claims.append({'conversation_id': 'tomb', 'start': start, 'end': end})
    return {
        'id': 'tomb',
        'v3_derived': True,
        'deleted': True,
        'status': 'completed',
        'v3_recording_ids': ['r'],
        'started_at': start,
        'finished_at': end,
        'transcript_segments': [
            {**s, 'start': s['start'] - segments[first]['start'], 'end': s['end'] - segments[first]['start']}
            for s in segments[first : last + 1]
        ],
    }


@pytest.mark.asyncio
@pytest.mark.parametrize('gap, lock', [(300, 300), (900, 900)])
async def test_valid_speech_either_side_of_a_deleted_card_survives(strict, monkeypatch, gap, lock):
    # The owner deleted the middle card of one stretch; its tombstone keeps the claim. The deleted
    # speech stays isolated in the tombstone's window (skipped), and the valid turns either side are
    # built as live cards, not joined into one window that time-matches the tombstone and is dropped.
    timing(monkeypatch, gap, lock)
    segments = speech(30)
    end = T0 + timedelta(seconds=segments[-1]['end'])
    put_recording(strict, segments, status='completed', landed=end)
    claims = []
    strict.rows[path('tomb')] = tombstone(segments, 10, 19, claims)
    strict.rows[path('r')]['claims'] = claims
    assert await reconcile_at(strict, monkeypatch, end + timedelta(seconds=max(gap, lock) + 60)) == 'committed'
    live = [r for r in derived(strict)]
    kept = {s['id'] for r in live for s in r.get('transcript_segments') or []}
    assert {f's{i}' for i in (*range(10), *range(20, 30))} <= kept, sorted(kept)
    assert not kept & {f's{i}' for i in range(10, 20)}
    assert strict.rows[path('tomb')]['deleted']


@pytest.mark.asyncio
async def test_one_ownership_index_per_plan(strict, monkeypatch):
    # The cap and both projections share one Ownership per plan (cost: one index, one rule).
    from utils.conversations.v3 import planner

    built = []
    real = planner.Ownership

    class Counting(real):
        def __init__(self, *args, **kwargs):
            built.append(1)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(planner, 'Ownership', Counting)
    timing(monkeypatch, 300, 300)
    segments = speech(300)
    end = T0 + timedelta(seconds=segments[-1]['end'])
    put_recording(strict, segments, status='in_progress', landed=end)
    assert await reconcile_at(strict, monkeypatch, end + timedelta(seconds=30)) == 'committed'
    assert built == [1]


@pytest.mark.asyncio
async def test_reconcile_parks_then_recovers_oversize_transcript_as_continuations(strict, monkeypatch):

    rng = random.Random(2918)
    segments = speech(100, step=10)
    for segment in segments:
        segment['text'] = ' '.join(base64.b64encode(rng.randbytes(21)).decode() for _ in range(500))
    now = T0 + timedelta(hours=1)
    put_recording(strict, segments, status='completed', landed=T0 + timedelta(minutes=17))
    # Each source recording fits individually. Only the derived union is oversized.
    start = 500
    strict.rows[path('r')]['transcript_segments'] = segments[:50]
    strict.rows[path('r')]['finished_at'] = T0 + timedelta(seconds=segments[49]['end'])
    strict.rows[path('r2')] = {
        **strict.rows[path('r')],
        'id': 'r2',
        'started_at': T0 + timedelta(seconds=start),
        'finished_at': T0 + timedelta(seconds=segments[-1]['end']),
        'transcript_segments': [{**s, 'start': s['start'] - start, 'end': s['end'] - start} for s in segments[50:]],
    }
    original_set = StrictFirestoreTransaction.set

    def checked_set(tx, ref, row, **kwargs):
        if row.get('v3_derived'):
            field = zlib.compress(json.dumps(row['transcript_segments']).encode())
            if len(field) > 1048487:
                raise InvalidArgument('The value of property "transcript_segments" is longer than 1048487 bytes')
        return original_set(tx, ref, row, **kwargs)

    monkeypatch.setattr(StrictFirestoreTransaction, 'set', checked_set)
    monkeypatch.setenv('CONVERSATIONS_V3_TRANSCRIPT_SIZE_CAP', 'off')
    # The per-property rejection parks the owner (backoff) instead of failing every retry with a 500.
    assert await reconcile_at(strict, monkeypatch, now) == 'blocked'
    assert not derived(strict)
    assert not strict.rows[path('r')]['claims']

    monkeypatch.delenv('CONVERSATIONS_V3_TRANSCRIPT_SIZE_CAP')
    assert await reconcile_at(strict, monkeypatch, now + timedelta(minutes=6)) == 'committed'
    rows = derived(strict)
    assert len(rows) > 1
    assert [s['id'] for row in rows for s in row['transcript_segments']] == [s['id'] for s in segments]
    assert not strict.rows[path('r')]['v3_pending']
    assert not strict.rows[path('r2')]['v3_pending']


@pytest.mark.asyncio
@pytest.mark.parametrize('delivery', ['together', 'incremental', 'switch_off'])
async def test_delayed_short_topics_across_recordings(strict, monkeypatch, delivery):
    timing(monkeypatch, 300, 300)
    monkeypatch.delenv('CONVERSATIONS_V3_SETTLE_ON_LANDING', raising=False)
    if delivery == 'switch_off':
        monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_ON_LANDING', 'off')
    arrivals = T0 + timedelta(hours=2)
    segment_count = 30
    for i in range(segment_count):
        rid = f'rotation-{i // 5}'
        at = T0 + timedelta(seconds=50 * i)
        landed = arrivals + timedelta(seconds=20 * (i + 1))
        row = strict.rows.setdefault(
            path(rid),
            {
                'id': rid,
                'recording': True,
                'source': 'omi',
                'status': 'completed',
                'started_at': at,
                'data_protection_level': 'standard',
                'transcript_segments': [],
            },
        )
        offset = (at - row['started_at']).total_seconds()
        row['transcript_segments'].append(
            {'id': str(i), 'text': 'word ' * 12, 'start': offset, 'end': offset + 1, 'is_user': True}
        )
        row.update(finished_at=at + timedelta(seconds=1), v3_pending=True, v3_speech_landed_at=landed)
        if delivery != 'together':
            assert await reconcile_at(strict, monkeypatch, landed) == 'committed'

    entries = [
        {
            'first_line': i + 1,
            'kind': {10: 'voice_work', 29: 'media'}.get(i, 'conversation'),
            'title': f'Topic {i}',
            'line': '',
            'people': [f'Speaker {i}'],
            'sections': [],
        }
        for i in range(segment_count)
    ]
    assert (
        await reconcile_at(strict, monkeypatch, landed + timedelta(minutes=6), outline_entries=entries) == 'committed'
    )
    rows = derived(strict)
    if delivery == 'switch_off':
        assert len(rows) == segment_count
        assert all(row['home_hidden_reason'] == 'below_word_minimum' for row in rows)
    else:
        assert [(row['kind'], len(row['transcript_segments'])) for row in rows] == [
            ('conversation', 29),
            ('media', 1),
        ]
        assert rows[0]['home_hidden'] is False


def scaled_budgets(monkeypatch, factor=10, guard=False):
    """Both estimate budgets and the commit-size limits / ``factor``: the same decisions on fewer lines. These
    tests write through the real commit codec (the fixture's stand-in stores speaker evidence in plaintext, which
    the reader strips, so evidence validation needs the real sidecar writer)."""
    from utils.conversations.v3 import size_check

    monkeypatch.setattr(store.conversations, '_prepare_conversation_for_write', REAL_PREPARE)

    planner = service.planner
    monkeypatch.setattr(planner, 'TRANSCRIPT_BUDGET', planner.TRANSCRIPT_BUDGET // factor)
    monkeypatch.setattr(planner, 'MAIN_TRANSCRIPT_BUDGET', planner.MAIN_TRANSCRIPT_BUDGET // factor)
    monkeypatch.setattr(size_check, 'FIELD_LIMIT', size_check.FIELD_LIMIT // factor)
    monkeypatch.setattr(size_check, 'DOCUMENT_LIMIT', size_check.DOCUMENT_LIMIT // factor)
    from database import conversations_v3_row_codec as row_codec

    # ``guard`` scales the commit's staged guard too (these fixtures' sources store their transcripts uncompressed).
    for module in (size_check, row_codec) if guard else (size_check,):
        monkeypatch.setattr(module, 'HARD_FIELD_LIMIT', row_codec.HARD_FIELD_LIMIT // factor)
        monkeypatch.setattr(module, 'HARD_DOCUMENT_LIMIT', row_codec.HARD_DOCUMENT_LIMIT // factor)
    return size_check


def decoding_loader(strict):
    """The default fixture read, decoded through the production ``decode_row`` (rows are stored encoded here)."""

    def load(uid, **kwargs):
        def read(cid, row):
            if isinstance(row.get('transcript_segments'), list):
                return {**deepcopy(row), '_v3_revision': 1}  # a test-authored source, plain as the fixture writes it
            snapshot = SimpleNamespace(exists=True, id=cid, update_time=1, to_dict=lambda: deepcopy(row))
            return {**store.decode_row(uid, snapshot), '_v3_revision': 1}

        recordings = {
            p[3]: read(p[3], r)
            for p, r in strict.rows.items()
            if len(p) == 4 and p[2] == 'conversations' and r.get('recording')
        }
        existing = {
            p[3]: read(p[3], r)
            for p, r in strict.rows.items()
            if len(p) == 4 and p[2] == 'conversations' and r.get('v3_derived')
        }
        return recordings, existing, []

    return load


async def run(strict, monkeypatch, now, **kwargs):
    return await reconcile_at(strict, monkeypatch, now, loader=decoding_loader(strict), **kwargs)


def decoded(row):
    """A stored row's transcript lines, decoded as the reader does."""
    raw = row['transcript_segments']
    if isinstance(raw, list):
        return raw
    return store.conversations.decode_transcript_segments_blob(
        UID, raw, bool(row.get('transcript_segments_compressed'))
    )


def visible(strict):
    return {row['id']: [s['id'] for s in decoded(row)] for row in derived(strict)}


def size_guard(monkeypatch, factor=1):
    """StrictFirestore with Firestore's property and document limits (/ ``factor``) on derived rows."""
    from utils.firestore_document_size import estimate_firestore_document_bytes as stored_size

    original_set = StrictFirestoreTransaction.set
    written = []

    def limited_set(tx, ref, row, **kwargs):
        if row.get('v3_derived'):
            field = stored_size({'transcript_segments': row.get('transcript_segments')}, None)
            document = stored_size(row, '/'.join(ref.path))
            written.append((field, document))
            if field > 1048487 // factor or document > 1024 * 1024 // factor:
                raise InvalidArgument('The value of property "transcript_segments" is longer than 1048487 bytes')
        return original_set(tx, ref, row, **kwargs)

    monkeypatch.setattr(StrictFirestoreTransaction, 'set', limited_set)
    return written


@pytest.mark.asyncio
async def test_checked_bytes_are_written_on_every_attempt(strict, monkeypatch):
    """Every row is sized with the commit codec before commit and written as exactly those bytes, across a retry."""
    from google.api_core.exceptions import Aborted

    from database.conversations_v3_row_codec import CHECKED_ENCODING
    from tests.unit.test_conversations_v3_engine import dinner_segments

    size_check = scaled_budgets(monkeypatch)
    checked = {}
    check = size_check.check

    def capture(uid, rows, existing):
        over = check(uid, rows, existing)
        checked.update({row['id']: deepcopy(row[CHECKED_ENCODING]) for row in rows if CHECKED_ENCODING in row})
        return over

    monkeypatch.setattr(size_check, 'check', capture)
    encoded = []
    encode = store.encode_row
    monkeypatch.setattr(
        store, 'encode_row', lambda uid, row, *args: encoded.append(row['id']) or encode(uid, row, *args)
    )
    written = []
    original_set = StrictFirestoreTransaction.set

    def contended_set(tx, ref, row, **kwargs):
        if row.get('v3_derived'):
            written.append(row['transcript_segments'])
            if len(written) == 1:
                raise Aborted('contention')  # the first attempt loses; the retry writes the same prepared row
        return original_set(tx, ref, row, **kwargs)

    monkeypatch.setattr(StrictFirestoreTransaction, 'set', contended_set)
    segments = dinner_segments(lines=70)
    end = T0 + timedelta(seconds=segments[-1]['end'])
    put_recording(strict, segments, status='completed', landed=end)
    assert await run(strict, monkeypatch, end + timedelta(hours=1)) == 'committed'
    (row,) = derived(strict)
    assert list(checked) == [row['id']] and row['id'] not in encoded
    assert len(written) == 2 and all(stored == checked[row['id']]['transcript_segments'] for stored in written)


@pytest.mark.asyncio
@pytest.mark.parametrize('cohesion', ['on', 'off'])
async def test_dinner_density_speech_stays_one_card_through_live_passes_and_end(strict, monkeypatch, cohesion):
    """Production shape at a tenth (702 lines in 65 minutes; main cut it 485 + 217 while live): one card from the
    first pass to End, under one id, its extent growing and its claims all naming it."""
    from tests.unit.test_conversations_v3_engine import dinner_segments

    scaled_budgets(monkeypatch)
    monkeypatch.setenv('CONVERSATIONS_V3_STRETCH_COHESION', cohesion)
    segments = dinner_segments(lines=70)
    card = None
    for count in (20, 40, 55, 70):
        landed = T0 + timedelta(seconds=segments[count - 1]['end'])
        put_recording(strict, segments[:count], status='in_progress', landed=landed)
        assert await run(strict, monkeypatch, landed + timedelta(seconds=30)) == 'committed'
        (row,) = derived(strict)
        assert row['status'] == 'in_progress' and [s['id'] for s in decoded(row)] == [s['id'] for s in segments[:count]]
        assert card is None or row['id'] == card
        card = row['id']
        assert {claim['conversation_id'] for claim in strict.rows[path('r')]['claims']} == {card}
    put_recording(strict, segments, status='completed', landed=landed)
    assert await run(strict, monkeypatch, landed + timedelta(minutes=10)) == 'committed'
    (row,) = derived(strict)
    assert row['id'] == card and len(decoded(row)) == 70 and row['status'] != 'in_progress'


@pytest.mark.asyncio
@pytest.mark.parametrize('case', ['one_more_line', 'revised_text', 're_outline'])
async def test_round5_live_counterexamples_never_reshuffle(strict, monkeypatch, case):
    """Round-5 review, at a tenth, run as two live passes.
    - one_more_line: the open card grows 70 -> 71 under its id (main: 48 locked + 22 -> 23).
    - revised_text: a card whose text is revised under the same ids keeps its id and lines (main: 41 + 4).
    - re_outline: an outline naming a new topic mid-card on the next pass; the open card grows under its id."""
    from tests.unit.test_conversations_v3_engine import dinner_segments

    scaled_budgets(monkeypatch)
    monkeypatch.setenv('CONVERSATIONS_V3_STRETCH_COHESION', 'on' if case == 'one_more_line' else 'off')
    segments = dinner_segments(lines=71, minutes=30)
    topic = {'kind': 'conversation', 'line': '', 'people': [], 'sections': []}
    one = [{'first_line': 1, 'title': 'Talk', **topic}]
    split = one + [{'first_line': 36, 'title': 'New', **topic}]

    async def live(lines, entries=one, revise=False):
        put = deepcopy(lines)
        if revise:
            for segment in put:
                segment['text'] = ' '.join([segment['text']] * 3)
        end = T0 + timedelta(seconds=put[-1]['end'])
        put_recording(strict, put, status='in_progress', landed=end)
        assert await run(strict, monkeypatch, end + timedelta(seconds=30), outline_entries=entries) == 'committed'
        return visible(strict)

    size = 45 if case == 'revised_text' else 70
    ((card, lines),) = (await live(segments[:size])).items()
    assert len(lines) == size
    if case == 'one_more_line':
        assert await live(segments[:71]) == {card: [s['id'] for s in segments[:71]]}
    elif case == 'revised_text':
        assert await live(segments[:45], revise=True) == {card: lines}
    else:
        # The open stretch keeps its cached outline, so the card grows under its id with no reshuffle.
        assert await live(segments[:71], split) == {card: [s['id'] for s in segments[:71]]}


@pytest.mark.asyncio
async def test_near_incompressible_speech_commits_under_the_limits(strict, monkeypatch, caplog):
    """With the real commit codec: a row the doubled estimate allows but that would store past the limits is
    planned with main's budget, and the pass commits with every row under Firestore's limits (scaled)."""
    from tests.unit.test_conversations_v3_engine import dinner_segments

    scaled_budgets(monkeypatch)
    written = size_guard(monkeypatch, factor=10)
    rng = random.Random(2918)
    segments = dinner_segments(lines=45, minutes=60)
    for segment in segments:
        segment['text'] = ' '.join(base64.b64encode(rng.randbytes(21)).decode() for _ in range(120))
    end = T0 + timedelta(seconds=segments[-1]['end'])
    put_recording(strict, segments, status='completed', landed=end)
    strict.rows[path('r')]['data_protection_level'] = 'enhanced'
    with caplog.at_level('INFO'):
        assert await run(strict, monkeypatch, end + timedelta(hours=1)) == 'committed'
    assert 'event=v3_transcript_size_check outcome=replan' in caplog.text
    assert len(derived(strict)) > 3 and written
    assert all(field <= 1048487 // 10 and document <= 1024 * 1024 // 10 for field, document in written)


def late_recording(rid, at, count, words, seed):
    rng = random.Random(seed)
    lines = [
        {
            'id': f'{rid}-{i}',
            'text': ' '.join(base64.b64encode(rng.randbytes(15)).decode() for _ in range(words)),
            'start': 2.0 + 4.5 * i,
            'end': 2.0 + 4.5 * i + 4,
            'is_user': True,
        }
        for i in range(count)
    ]
    return lines, {
        'id': rid,
        'recording': True,
        'source': 'omi',
        'status': 'completed',
        'started_at': at,
        'finished_at': at + timedelta(seconds=lines[-1]['end']),
        'data_protection_level': 'standard',
        'transcript_segments': lines,
        'v3_pending': True,
        'v3_pending_since': at + timedelta(minutes=20),
        'v3_speech_landed_at': at + timedelta(minutes=20),
    }


@pytest.mark.asyncio
@pytest.mark.parametrize('case', ['small', 'storable', 'overflow', 'all_ids_revised', 'last_id_revised', 'two_sources'])
async def test_late_speech_into_a_locked_card(strict, monkeypatch, case):
    """Round-5/6 reviews, at a tenth with the real commit codec. A 70-line card locks at an owner End 280 s after its
    last word, then late speech lands after the last word and before that End.
    - small / storable: the card appends it exactly as main, even past the soft limits (below the hard ones);
    - overflow: past Firestore's hard limits only the new speech moves, to continuations each of which stores; the
      card's transcript and claims are unchanged; with routing disabled the pass parks, as on main;
    - all_ids_revised / last_id_revised: the card's source is re-issued under new ids with the same words and
      timing; the append dedupe still holds those lines, so no line is duplicated and no turn reissued;
    - two_sources: two late recordings, each storable, together too large: continuations are partitioned."""
    from tests.unit.test_conversations_v3_engine import dinner_segments
    from utils.conversations.v3 import locked_append

    factor = 20 if case == 'two_sources' else 10  # the heaviest case at a twentieth, for the per-test budget
    size_check = scaled_budgets(monkeypatch, factor)
    written = size_guard(monkeypatch, factor=factor)
    first = dinner_segments(lines=700 // factor, minutes=30)
    last = T0 + timedelta(seconds=first[-1]['end'])
    put_recording(strict, first, status='completed', landed=last)
    assert await run(strict, monkeypatch, last + timedelta(minutes=10)) == 'committed'
    (card,) = derived(strict)
    assert len(decoded(card)) == len(first)  # main would have cut it near 0.7 of that
    strict.rows[path(card['id'])].update({service.planner.CUT_FIELD: last + timedelta(seconds=280), 'manual_end': True})
    claims = deepcopy(strict.rows[path('r')]['claims'])
    stored = [(s['id'], s['text']) for s in decoded(strict.rows[path(card['id'])])]
    if case in ('all_ids_revised', 'last_id_revised'):
        source = strict.rows[path('r')]['transcript_segments']
        for segment in source if case == 'all_ids_revised' else source[-1:]:
            segment['id'] = f"revised-{segment['id']}"
        strict.rows[path('r')]['v3_pending'] = True
    shape = {'small': (2, 4), 'storable': (38, 120), 'two_sources': (16, 120)}.get(case, (60, 120))
    late = []
    for index in range(2 if case == 'two_sources' else 1):
        lines, row = late_recording(f'late{index}', last + timedelta(seconds=1 + 2 * index), *shape, seed=index)
        strict.rows[path(row['id'])] = row
        late.extend(lines)
    written.clear()
    assert await run(strict, monkeypatch, last + timedelta(minutes=30)) == 'committed'
    rows = derived(strict)
    kept = next(row for row in rows if row['id'] == card['id'])
    others = [row for row in rows if row['id'] != card['id']]
    assert all(claim in strict.rows[path('r')]['claims'] for claim in claims)
    assert all(f <= size_check.HARD_FIELD_LIMIT and d <= size_check.HARD_DOCUMENT_LIMIT for f, d in written)
    if case in ('small', 'storable'):
        assert not others and len(decoded(kept)) > len(stored)
        if case == 'storable':
            assert max(f for f, _ in written) > size_check.FIELD_LIMIT  # past the soft limit, main's append
        return
    assert [(s['id'], s['text']) for s in decoded(kept)] == stored  # the locked card is unchanged
    published = [s['id'] for row in others for s in decoded(row)]
    assert sorted(published) == sorted(s['id'] for s in late)  # only the new speech, each line once
    assert len(others) >= (2 if case == 'two_sources' else 1)
    late_claims = {
        c['conversation_id']
        for rid in ('late0', 'late1')
        for c in (strict.rows.get(path(rid)) or {}).get('claims') or []
    }
    assert late_claims == {row['id'] for row in others}
    if case == 'overflow':
        # Without the routing the grown card is past the limits and the pass parks, as on main.
        for rid in ('late0',):
            strict.rows[path(rid)].update(v3_pending=True, claims=[])
        for row in others:
            strict.rows.pop(path(row['id']))
        # Without the routing (and without the size check) the grown card is past the
        # hard limits; the commit refuses it before sending and the pass parks, as on main.
        monkeypatch.setattr(locked_append, 'overflows', lambda *args: False)
        monkeypatch.setattr(service.size_check, 'check', lambda *args: (set(), set()))
        assert await run(strict, monkeypatch, last + timedelta(minutes=40)) == 'blocked'


@pytest.mark.asyncio
async def test_late_turn_inside_a_locked_cards_audio_stays_playable(strict, monkeypatch):
    """Round-14 review, at a tenth: an overflowing late append whose new turns include a distinct 0.7 s turn inside
    the locked card's own claimed audio. That turn stays on the card (only the card can play it), only the other
    recording's speech moves, and every row's playback pieces cover every transcript turn it serves."""
    from tests.unit.test_conversations_v3_engine import dinner_segments

    size_check = scaled_budgets(monkeypatch)
    size_guard(monkeypatch, factor=10)
    first = dinner_segments(lines=70, minutes=30)
    last = T0 + timedelta(seconds=first[-1]['end'])
    put_recording(strict, first, status='completed', landed=last)
    strict.rows[path('r')]['audio_files'] = [{'id': 'fr', 'started_at': T0, 'duration': first[-1]['end'] + 1}]
    assert await run(strict, monkeypatch, last + timedelta(minutes=10)) == 'committed'
    (card,) = derived(strict)
    strict.rows[path(card['id'])].update({service.planner.CUT_FIELD: last + timedelta(seconds=280), 'manual_end': True})
    stored = [(s['id'], s['text']) for s in decoded(strict.rows[path(card['id'])])]
    turn = {**first[34], 'id': 'inside', 'text': 'A distinct short turn.', 'start': first[34]['end'] + 0.5}
    turn['end'] = turn['start'] + 0.7
    put_recording(strict, sorted([*first, turn], key=lambda s: s['start']), status='completed', landed=last)
    lines, row = late_recording('late0', last + timedelta(seconds=1), 60, 120, seed=0)
    strict.rows[path('late0')] = {
        **row,
        'audio_files': [{'id': 'fl', 'started_at': row['started_at'], 'duration': 300}],
    }
    assert await run(strict, monkeypatch, last + timedelta(minutes=30)) == 'committed'
    rows = derived(strict)
    kept = next(r for r in rows if r['id'] == card['id'])
    assert sorted((s['id'], s['text']) for s in decoded(kept)) == sorted([*stored, ('inside', turn['text'])])
    others = [r for r in rows if r['id'] != card['id']]
    assert others and sorted(s['id'] for r in others for s in decoded(r)) == sorted(s['id'] for s in lines)
    assert_playable(rows, {'r': T0, 'late0': row['started_at']})
    assert size_check


def assert_playable(rows, origins):
    """Every transcript turn a row serves lies inside one of its playback pieces (recording id -> audio origin)."""
    for each in rows:
        pieces = [
            (
                origins[p['recording_id']] + timedelta(seconds=p['start']),
                origins[p['recording_id']] + timedelta(seconds=p['end']),
            )
            for p in each['recording_pieces']
        ]
        for segment in decoded(each):
            start = each['started_at'] + timedelta(seconds=segment['start'])
            end = each['started_at'] + timedelta(seconds=segment['end'])
            assert any(a <= start and end <= b for a, b in pieces), (each['id'], segment['id'])


# (originals stamped, in-claim turns, late turns stamped/not in order, sidecar capacity, late turns keeping their own)
EVIDENCE_CASES = {
    'unstamped': (False, 10, (None,), 25, ()),
    'stamped': (True, 10, (True,), 25, (0,)),
    'mixed': (True, 5, (True, False), 31, (0,)),
    'alternating': (True, 5, (True, False, True, False), 32, (0, 1)),
}


@pytest.mark.asyncio
@pytest.mark.parametrize('case', list(EVIDENCE_CASES))
async def test_evidence_only_overflow_keeps_claim_bound_turns_on_the_locked_card(strict, monkeypatch, case):
    """Round-14 review, at a tenth: a locked card whose placements carry no timing stamps (only per-segment sidecars,
    MAX_SEGMENTS per row, keep them), then a same-length revision with ten distinct 0.7 s turns inside its claim and
    ten older turns omitted. The grown card loses evidence but is within the hard limits, so all ten stay on it, as
    on main (the codec's fallback keeps what it can), and play from its own pieces: 10/10, on re-arm too.
    Round-15 review: plus one five-word late turn from a later recording, which as its own row Home would hide
    (``below_word_minimum``): it stays on the visible card too, as main, 11/11 playable, on re-arm too.
    Round-16 review (``stamped``): the originals carry batch timing stamps and the late turn a valid stamp in its own
    unit, while the ten unstamped in-claim turns still overflow the sidecars. As on main, the committed bytes keep every
    original placement and the late turn's own, on re-arm too.
    Round-17 review (``mixed``: 250 + 5 + 2 lines, the sidecars hold 256; ``alternating``): late turns are chosen in
    order, each keeping its own placement only if every placement already kept stays. The committed bytes keep every
    original and in-claim placement plus exactly those late turns', on re-arm too.
    Round-18 review: the choice is made by the storage's capacity rules, not by probes; the card is encoded at most
    twice per pass (its overflow probe and its committed bytes)."""
    from tests.unit.test_conversations_v3_engine import dinner_segments
    from utils.conversations import speaker_grouping_storage as storage

    stamped, count, late_stamps, capacity, keeping = EVIDENCE_CASES[case]
    size_check = scaled_budgets(monkeypatch)
    encodes, real_prepare = Counter(), size_check.prepare

    def counted(uid, row, prior):
        encodes[row['id']] += 1
        return real_prepare(uid, row, prior)

    monkeypatch.setattr(size_check, 'prepare', counted)
    monkeypatch.setattr(storage, 'MAX_SEGMENTS', capacity)
    size_guard(monkeypatch, factor=10)
    first = dinner_segments(lines=25, minutes=10)
    for index, segment in enumerate(() if stamped else first):
        segment['provider_speaker'] = {'provider': 'soniox', 'id': index % 3}  # no unit, no timing store
    last = T0 + timedelta(seconds=first[-1]['end'])
    put_recording(strict, first, status='completed', landed=last)
    strict.rows[path('r')]['audio_files'] = [{'id': 'fr', 'started_at': T0, 'duration': first[-1]['end'] + 1}]
    assert await run(strict, monkeypatch, last + timedelta(minutes=10)) == 'committed'
    (card,) = derived(strict)
    strict.rows[path(card['id'])].update({service.planner.CUT_FIELD: last + timedelta(seconds=280), 'manual_end': True})
    stored = [s['id'] for s in decoded(strict.rows[path(card['id'])])]
    turns = [
        {**first[i], 'id': f'new-{i}', 'text': f'Distinct turn {i}.', 'start': first[i]['end'] + 0.5}
        for i in range(12, 12 + count)
    ]
    for turn in turns:
        turn['end'] = turn['start'] + 0.7
        turn['provider_speaker'] = {'provider': 'soniox', 'id': 1}  # no unit, no timing store
    put_recording(strict, sorted([*first[10:], *turns], key=lambda s: s['start']), status='completed', landed=last)
    shorts = []
    for index, stamp in enumerate(late_stamps):
        short = {
            'id': f'short-{index}',
            'text': 'Okay see you there then.',
            'start': 2.0 + 2 * index,
            'end': 3.5 + 2 * index,
            'is_user': True,
        }
        if stamp is not None:
            short['provider_speaker'] = {'provider': 'soniox', 'id': 2}
        if stamp:
            short['provider_speaker'].update(scope=f'final:batch:late:{index}', timing_store='batch')  # its own unit
        shorts.append(short)
    at = last + timedelta(seconds=1)
    put_source(strict, 'late0', at, shorts, status='completed', landed=last, level='standard')
    strict.rows[path('late0')]['audio_files'] = [{'id': 'fl', 'started_at': at, 'duration': 20}]
    for rearm in (False, True):
        if rearm:
            for rid in ('r', 'late0'):
                strict.rows[path(rid)]['v3_pending'] = True
        encodes.clear()
        assert await run(strict, monkeypatch, last + timedelta(minutes=30 + 10 * rearm)) == 'committed'
        assert encodes[card['id']] <= 2, encodes
        (kept,) = derived(strict)
        assert kept['id'] == card['id'] and not kept['home_hidden']
        assert sorted(s['id'] for s in decoded(kept)) == sorted(
            [*stored, *(t['id'] for t in turns), *(s['id'] for s in shorts)]
        )
        assert_playable([kept], {'r': T0, 'late0': at})
        if stamped:
            segments = deepcopy(decoded(kept))
            assert storage.reveal_segments(segments, UID, report_rejection=False)
            placed = {s['id'] for s in segments if isinstance(s.get('provider_speaker'), dict)}
            claimed = {t['id'] for t in turns} if count + len(keeping) + len(stored) <= capacity else set()
            assert placed == {*stored, *claimed, *(shorts[index]['id'] for index in keeping)}, (case, rearm)


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['conversation', 'media', 'background', 'media-toggle'])
async def test_a_required_continuation_shows_as_its_visible_owner(strict, monkeypatch, kind):
    """Round-16/17 reviews, at a twentieth: a visible End card grows from 35 to 54 lines, to 49,872 B field /
    51,023 B document (the review's 450 -> 777 lines, 1,043,824 / 1,045,746 B). Ten more turns, 140 words, from
    another late source would pass the hard limits, so they need a continuation. Main shows them on its visible card
    at once; the continuation takes the owner's effective Home visibility on its first committed write, whatever
    the classification (conversation, media, recognized background: each would hide it as its own row), keeps its
    own classification, plays 10/10, and stays visible on re-arm.
    Round-18 review: the End stays the owner's alone. Once the continuation has settled, re-arm leaves exactly one
    End, no cut stamp on the continuation and no processing re-queued. ``media-toggle``: manual-End Home visibility
    is off for the first two passes and on when the ten turns land; the continuation follows the owner as planned in
    that pass (visible), not as it was stored (hidden)."""
    from tests.unit.test_conversations_v3_engine import dinner_segments

    size_check = scaled_budgets(monkeypatch, 20)
    written = size_guard(monkeypatch, factor=20)
    toggle = kind == 'media-toggle'
    kind = 'media' if toggle else kind
    monkeypatch.setenv('CONVERSATIONS_V3_MANUAL_END_HOME_VISIBLE', 'off' if toggle else 'on')
    outline = [{'first_line': 1, 'kind': kind, 'title': 'Talk', 'line': '', 'people': [], 'sections': []}]
    first = dinner_segments(lines=35, minutes=15)
    last = T0 + timedelta(seconds=first[-1]['end'])
    put_recording(strict, first, status='completed', landed=last)
    assert await run(strict, monkeypatch, last + timedelta(minutes=10), outline_entries=outline) == 'committed'
    (card,) = derived(strict)
    end = last + timedelta(seconds=280)  # the owner's End, recorded on its source as the End writes it
    strict.rows[path(card['id'])].update({service.planner.CUT_FIELD: end, 'manual_end': True})
    strict.rows[path('r')].update(v3_manual_end=True, finished_at=end)
    lines, row = late_recording('late0', last + timedelta(seconds=1), 19, 120, seed=0)
    strict.rows[path('late0')] = row
    assert await run(strict, monkeypatch, last + timedelta(minutes=30), outline_entries=outline) == 'committed'
    (grown,) = derived(strict)
    assert grown['id'] == card['id'] and grown['home_hidden'] is toggle and len(decoded(grown)) == 54
    assert size_check.FIELD_LIMIT < max(f for f, _ in written) <= size_check.HARD_FIELD_LIMIT
    at = strict.rows[path('late0')]['finished_at'] + timedelta(seconds=1)  # after every card line, before the End
    ten, row = late_recording('late1', at, 10, 14, seed=1)
    strict.rows[path('late1')] = {**row, 'audio_files': [{'id': 'f1', 'started_at': at, 'duration': 60}]}
    monkeypatch.setenv('CONVERSATIONS_V3_MANUAL_END_HOME_VISIBLE', 'on')
    for rearm in (False, True):
        if rearm:
            settled = {'status': 'completed', 'v3_process_pending': False, 'v3_notes_written': True}
            strict.rows[path(continuation['id'])].update(settled)  # its processing ran
            strict.rows[path('late1')]['v3_pending'] = True
        now = last + timedelta(minutes=40 + 10 * rearm)
        assert await run(strict, monkeypatch, now, outline_entries=outline) == 'committed'
        rows = derived(strict)
        owner = next(r for r in rows if r['id'] == card['id'])
        (continuation,) = [r for r in rows if r['id'] != card['id']]
        assert sorted(s['id'] for s in decoded(continuation)) == sorted(s['id'] for s in ten)
        assert owner['home_hidden'] is False and continuation['home_hidden'] is False  # from its first write
        assert continuation['kind'] == grown['kind']
        assert [r['id'] for r in rows if r['manual_end']] == [card['id']]  # one End, the owner's
        assert not continuation.get(service.planner.CUT_FIELD)
        if rearm:
            assert continuation['status'] == 'completed' and not continuation.get('v3_process_pending')
        assert_playable([continuation], {'late1': at})


@pytest.mark.asyncio
@pytest.mark.parametrize('case', ['unrevealable', 'over_limit'])
async def test_a_selection_past_the_hard_limits_never_leaves_late_speech_pending(strict, monkeypatch, case):
    """Round-19 review, at a twentieth: a visible media End card with unstamped placements grows near the hard limits
    (the 450 -> 777 replay). Ten unstamped late turns overflow the sidecars, so the plain append drops evidence and
    stores; giving them their placement back would pass the hard limits.
    - unrevealable (the review's geometry: 12 of the card's lines placed, 13 sidecars, the late turns past them): the
      reader reveals no sidecar that far down, so none is chosen; the card's own sidecars still make that row pass
      the hard limits, so the late turns go to a visible continuation;
    - over_limit (every card line placed, nine sidecars to spare at positions the reader reveals): the chosen
      evidence passes the hard limits, so the ten turns go to a visible continuation instead.
    Either way the pass commits: every line stored once and visible, nothing pending, stable on re-arm."""
    from tests.unit.test_conversations_v3_engine import dinner_segments
    from utils.conversations import speaker_grouping_storage as storage

    size_check = scaled_budgets(monkeypatch, 20)
    written = size_guard(monkeypatch, factor=20)
    count, label = (22, '') if case == 'unrevealable' else (11, 'x' * 300)  # over_limit: realistic sidecar sizes
    monkeypatch.setattr(storage, 'MAX_SEGMENTS', 13 if case == 'unrevealable' else 35 + count + 9)
    outline = [{'first_line': 1, 'kind': 'media', 'title': 'Show', 'line': '', 'people': [], 'sections': []}]

    def place(segments, speaker):
        for segment in segments:
            segment['provider_speaker'] = {'provider': 'soniox', 'id': f'{speaker}{label}'}  # no unit, no timing

    first = dinner_segments(lines=35, minutes=15)
    for segment in first:
        segment.pop('provider_speaker', None)
    place(first[:12] if case == 'unrevealable' else first, 0)
    last = T0 + timedelta(seconds=first[-1]['end'])
    put_recording(strict, first, status='completed', landed=last)
    assert await run(strict, monkeypatch, last + timedelta(minutes=10), outline_entries=outline) == 'committed'
    (card,) = derived(strict)
    end = last + timedelta(seconds=280)
    strict.rows[path(card['id'])].update({service.planner.CUT_FIELD: end, 'manual_end': True})
    strict.rows[path('r')].update(v3_manual_end=True, finished_at=end)
    middle, row = late_recording('late0', last + timedelta(seconds=1), count, 120, seed=0)
    place(middle if case == 'over_limit' else (), 2)
    strict.rows[path('late0')] = row
    assert await run(strict, monkeypatch, last + timedelta(minutes=30), outline_entries=outline) == 'committed'
    (grown,) = derived(strict)
    assert len(decoded(grown)) == 35 + count and not grown['home_hidden']
    at = strict.rows[path('late0')]['finished_at'] + timedelta(seconds=1)
    ten, row = late_recording('late1', at, 10, 14, seed=1)
    place(ten, 1)
    strict.rows[path('late1')] = {**row, 'audio_files': [{'id': 'f1', 'started_at': at, 'duration': 60}]}
    every = sorted(s['id'] for s in [*first, *middle, *ten])
    for rearm in (False, True):
        if rearm:
            strict.rows[path('late1')]['v3_pending'] = True
        written.clear()
        now = last + timedelta(minutes=40 + 10 * rearm)
        assert await run(strict, monkeypatch, now, outline_entries=outline) == 'committed'
        rows = derived(strict)
        assert sorted(s['id'] for r in rows for s in decoded(r)) == every  # each line stored once
        assert all(not r['home_hidden'] for r in rows)  # and visible
        assert not any(strict.rows[path(rid)].get('v3_pending') for rid in ('r', 'late0', 'late1'))
        assert all(f <= size_check.HARD_FIELD_LIMIT and d <= size_check.HARD_DOCUMENT_LIMIT for f, d in written)


@pytest.mark.asyncio
async def test_a_reduced_locked_row_past_the_hard_limits_appends_as_main(strict, monkeypatch):
    """Round-20 review, at a twentieth: the near-limit End card with unstamped placements, conversation kind, one
    40-word turn inside its claim, and ten unclaimed 16-word turns with unstamped placements. The plain append drops
    the card's sidecars and stores (44,960 B field / 46,667 B document); the reduced row, the card plus its in-claim
    turn, keeps them and would not (52,876 B document). The ten turns are visible on their own, so nothing is chosen;
    the reduced row is still checked, and the measured plain append commits: every line once, visible, nothing
    pending, stable on re-arm."""
    from tests.unit.test_conversations_v3_engine import dinner_segments
    from utils.conversations import speaker_grouping_storage as storage

    size_check = scaled_budgets(monkeypatch, 20)
    written = size_guard(monkeypatch, factor=20)
    monkeypatch.setattr(storage, 'MAX_SEGMENTS', 13)
    label, rng = 'x' * 600, random.Random(40)  # realistic sidecar sizes
    first = dinner_segments(lines=35, minutes=15)
    for index, segment in enumerate(first):
        segment.pop('provider_speaker', None)
        if index < 12:
            segment['provider_speaker'] = {'provider': 'soniox', 'id': f'{index % 3}{label}'}  # no unit, no timing
    last = T0 + timedelta(seconds=first[-1]['end'])
    end = last + timedelta(seconds=280)
    put_recording(strict, first, status='completed', landed=last)
    assert await run(strict, monkeypatch, last + timedelta(minutes=10)) == 'committed'
    (card,) = derived(strict)
    strict.rows[path(card['id'])].update({service.planner.CUT_FIELD: end, 'manual_end': True})
    strict.rows[path('r')].update(v3_manual_end=True, finished_at=end)
    middle, row = late_recording('late0', last + timedelta(seconds=1), 19, 120, seed=0)
    strict.rows[path('late0')] = row
    assert await run(strict, monkeypatch, last + timedelta(minutes=30)) == 'committed'
    text = ' '.join(base64.b64encode(rng.randbytes(15)).decode() for _ in range(40))
    inside = {**first[20], 'id': 'inside', 'text': text, 'start': first[20]['end'] + 0.3}
    inside['end'] = inside['start'] + 0.9
    inside.pop('provider_speaker', None)
    put_recording(strict, sorted([*first, inside], key=lambda s: s['start']), status='completed', landed=last)
    strict.rows[path('r')].update(v3_manual_end=True, finished_at=end)
    at = strict.rows[path('late0')]['finished_at'] + timedelta(seconds=1)
    ten, row = late_recording('late1', at, 10, 16, seed=1)
    for segment in ten:
        segment['provider_speaker'] = {'provider': 'soniox', 'id': f'1{label}'}
    strict.rows[path('late1')] = {**row, 'audio_files': [{'id': 'f1', 'started_at': at, 'duration': 60}]}
    every = sorted(s['id'] for s in [*first, inside, *middle, *ten])
    for rearm in (False, True):
        if rearm:
            for rid in ('r', 'late1'):
                strict.rows[path(rid)]['v3_pending'] = True
        written.clear()
        assert await run(strict, monkeypatch, last + timedelta(minutes=40 + 10 * rearm)) == 'committed'
        rows = derived(strict)
        assert sorted(s['id'] for r in rows for s in decoded(r)) == every  # each line stored once
        assert all(not r['home_hidden'] for r in rows)
        assert not any(strict.rows[path(rid)].get('v3_pending') for rid in ('r', 'late0', 'late1'))
        assert all(f <= size_check.HARD_FIELD_LIMIT and d <= size_check.HARD_DOCUMENT_LIMIT for f, d in written)


@pytest.mark.asyncio
@pytest.mark.parametrize('case', ['on_open', 'owner_deleted', 'deleted_then_open', 'unlinked_then_open'])
async def test_a_continuation_resolves_its_owner_on_a_narrow_load(strict, monkeypatch, case):
    """Round-19 review, at a twentieth, through the production loader: the 450 -> 777 media End card and its settled
    ten-turn continuation.
    - on_open (round 20): the continuation's outline failed when it was written (the real failure patch); opening it
      reads only it and its source, not the owner, and recovers the outline. It takes neither the owner's End nor its
      cut, the failure clears, and no processing is added for the End the owner holds, through re-arm.
    - owner_deleted: the owner's claims are released, the owner removed and the continuation's source re-armed twice;
      the continuation keeps no link to the removed owner, keeps the consumed End receipt, and takes no End and no
      processing.
    - deleted_then_open / unlinked_then_open (round 21): written with a failed outline, the owner deleted, then the
      continuation opened at once, or after a pass that already cleared its link. The consumed End receipt still marks
      it a companion: the failure clears with no processing, no End, through two re-arms."""
    from tests.unit.test_conversations_v3_engine import dinner_segments
    from utils.conversations.v3 import manual_cuts

    scaled_budgets(monkeypatch, 20)
    size_guard(monkeypatch, factor=20)
    loader = production_loader(strict, monkeypatch)
    outline = [{'first_line': 1, 'kind': 'media', 'title': 'Show', 'line': '', 'people': [], 'sections': []}]
    first = dinner_segments(lines=35, minutes=15)
    last = T0 + timedelta(seconds=first[-1]['end'])
    put_recording(strict, first, status='completed', landed=last)
    end = last + timedelta(seconds=280)  # the owner's End (experiment end_open_conversation)
    monkeypatch.setattr(manual_cuts, 'enabled', lambda uid: True)
    monkeypatch.setattr(manual_cuts, 'load', lambda uid, eligible: [end])

    async def reconcile(minutes, **kwargs):
        now = last + timedelta(minutes=minutes)
        return await reconcile_at(strict, monkeypatch, now, outline_entries=outline, loader=loader, **kwargs)

    monkeypatch.setenv('OMI_V3_SUMMARY_FIRST_OPEN_GATING', 'true')
    assert await reconcile(10) == 'committed'
    (card,) = derived(strict)
    assert card['manual_end'] and card[service.planner.CUT_FIELD] == end
    strict.rows[path('late0')] = late_recording('late0', last + timedelta(seconds=1), 19, 120, seed=0)[1]
    assert await reconcile(30) == 'committed'
    at = strict.rows[path('late0')]['finished_at'] + timedelta(seconds=1)
    strict.rows[path('late1')] = late_recording('late1', at, 10, 14, seed=1)[1]
    failed = case != 'owner_deleted'
    if failed:  # the continuation is written with a failed outline (out of range: the fallback)
        broken = [{**outline[0], 'first_line': 999}]
        now = last + timedelta(minutes=40)
        assert await reconcile_at(strict, monkeypatch, now, outline_entries=broken, loader=loader) == 'committed'
    else:
        assert await reconcile(40) == 'committed'
    (continuation,) = [r for r in derived(strict) if r['id'] != card['id']]
    assert continuation[service.planner.HOME_OWNER_FIELD] == card['id']
    if case == 'on_open':
        assert continuation['v3_process_failure_reason'] == 'outline' and continuation['status'] == 'completed'
        assert await reconcile(50, on_open=True, conversation_id=continuation['id']) == 'committed'
        for minutes in (60, 70):
            strict.rows[path('late1')]['v3_pending'] = True
            assert await reconcile(minutes) == 'committed'
            rows = derived(strict)
            assert [r['id'] for r in rows if r['manual_end']] == [card['id']]  # one End, the owner's
            after = strict.rows[path(continuation['id'])]
            assert not after.get(service.planner.CUT_FIELD) and after['status'] == 'completed'
            assert not after.get('v3_process_pending') and not after.get('v3_process_failed')
        return
    if not failed:
        settled = {'status': 'completed', 'v3_process_pending': False, 'v3_notes_written': True}
        strict.rows[path(continuation['id'])].update(settled)  # its processing ran
    for rid in ('r', 'late0'):  # the owner's deletion releases its claims; then it is gone
        source = strict.rows[path(rid)]
        source['claims'] = [c for c in source.get('claims') or [] if c['conversation_id'] != card['id']]
    strict.rows.pop(path(card['id']))
    if case == 'unlinked_then_open':
        strict.rows[path('late1')]['v3_pending'] = True
        assert await reconcile(45) == 'committed'
        assert service.planner.HOME_OWNER_FIELD not in strict.rows[path(continuation['id'])]
    if failed:
        assert await reconcile(48, on_open=True, conversation_id=continuation['id']) == 'committed'
    for minutes in (50, 60):
        if minutes == 60 or not failed:
            strict.rows[path('late1')]['v3_pending'] = True
            assert await reconcile(minutes) == 'committed'
        after = strict.rows[path(continuation['id'])]
        assert service.planner.HOME_OWNER_FIELD not in after
        assert after[service.planner.HOME_CUT_FIELD] == end  # the consumed End receipt stays
        assert not after['manual_end'] and not after.get(service.planner.CUT_FIELD)  # no inherited End
        assert after['status'] == 'completed' and not after.get('v3_process_pending')
        assert not after.get('v3_process_failed')


def entropy_lines(prefix, count, words, seed, step=10.0):
    rng = random.Random(seed)
    return [
        {
            'id': f'{prefix}-{i}',
            'text': ' '.join(base64.b64encode(rng.randbytes(15)).decode() for _ in range(words)),
            'start': step * i,
            'end': step * i + step - 1,
            'is_user': True,
        }
        for i in range(count)
    ]


def put_source(strict, rid, at, segments, *, status, landed, level='enhanced'):
    current = strict.rows.get(path(rid), {})
    strict.rows[path(rid)] = {
        **current,
        'id': rid,
        'recording': True,
        'source': 'omi',
        'status': status,
        'started_at': at,
        'finished_at': at + timedelta(seconds=segments[-1]['end']),
        'data_protection_level': level,
        'transcript_segments': segments,
        'claims': current.get('claims', []),
        'v3_pending': True,
        'v3_pending_since': current.get('v3_pending_since') or landed,
        'v3_speech_landed_at': landed,
    }


def placements_of(rows):
    from utils.conversations.speaker_grouping_storage import reveal_segments

    found = []
    for row in rows:
        segments = deepcopy(decoded(row))
        assert reveal_segments(segments, UID, report_rejection=False)
        found.extend(isinstance(s.get('provider_speaker'), dict) for s in segments)
    return found


@pytest.mark.asyncio
@pytest.mark.parametrize('cap', ['on', 'off'])
async def test_late_speech_of_the_same_unit_keeps_every_placement(strict, monkeypatch, cap):
    """Round-8 review (580 published lines, then 220 new lines of the same batch unit before the owner End), at a
    tenth: appended, the unit would pass the storage's per-unit cap and lose every placement. The new lines go to a
    continuation, the card stays exactly as published, and all 100 lines keep their placement (main: 800/800).
    Round-14 review: with ``CONVERSATIONS_V3_TRANSCRIPT_SIZE_CAP=off`` the card appends all of it, as main (801 at
    full scale with the in-claim turn), on re-arm too."""
    from tests.unit.test_conversations_v3_engine import dinner_segments
    from utils.conversations import speaker_grouping_storage as storage

    monkeypatch.setenv('CONVERSATIONS_V3_TRANSCRIPT_SIZE_CAP', cap)
    scaled_budgets(monkeypatch)
    for name in (
        'MAX_SEGMENTS',
        'MAX_BYTES',
        'MAX_ENCODED_BYTES',
        'MAX_TIMING_TOTAL_BYTES',
        'MAX_TIMING_TOTAL_ENCODED_BYTES',
        'MAX_TIMING_UNITS',
    ):
        monkeypatch.setattr(storage, name, getattr(storage, name) // 10)
    size_guard(monkeypatch, factor=10)
    segments = dinner_segments(lines=100, minutes=40)
    for segment in segments:
        segment['provider_speaker']['scope'] = 'final:batch:one-unit'
    first, rest = segments[:70], segments[70:]
    last = T0 + timedelta(seconds=first[-1]['end'])
    put_recording(strict, first, status='completed', landed=last)
    assert await run(strict, monkeypatch, last + timedelta(minutes=10)) == 'committed'
    (card,) = derived(strict)
    published = [(s['id'], s['text']) for s in decoded(card)]
    assert len(published) == 70 and all(placements_of([card]))
    strict.rows[path(card['id'])].update({service.planner.CUT_FIELD: last + timedelta(seconds=280), 'manual_end': True})
    origin = T0 + timedelta(seconds=rest[0]['start'])
    late = [{**s, 'start': 2.0 + 9 * i, 'end': 2.0 + 9 * i + 8} for i, s in enumerate(rest)]
    put_source(
        strict,
        'r2',
        last + timedelta(seconds=1),
        late,
        status='completed',
        landed=last + timedelta(minutes=20),
        level='standard',
    )
    assert origin
    turn = {**first[34], 'id': 'inside', 'text': 'A distinct short turn.', 'start': first[34]['end'] + 0.5}
    turn['end'] = turn['start'] + 0.7
    put_recording(strict, sorted([*first, turn], key=lambda s: s['start']), status='completed', landed=last)
    for rearm in (False, True):
        if rearm:
            strict.rows[path('r2')]['v3_pending'] = True
        assert await run(strict, monkeypatch, last + timedelta(minutes=30 + 10 * rearm)) == 'committed'
        rows = derived(strict)
        kept = next(row for row in rows if row['id'] == card['id'])
        if cap == 'off':
            assert rows == [kept] and len(decoded(kept)) == 101  # main: one card of every line
            continue
        assert sorted((s['id'], s['text']) for s in decoded(kept)) == sorted([*published, ('inside', turn['text'])])
        found = placements_of(rows)
        assert len(found) == 101 and all(found)


@pytest.mark.asyncio
@pytest.mark.parametrize('cohesion', ['off', 'on'])
async def test_reoutline_at_end_keeps_a_published_live_card(strict, monkeypatch, cohesion):
    """Round-8 review (cohesion off, a 702-line live card, a new topic at line 351 once the stretch ends), at a
    tenth: the card keeps every published line and its id; main kept 485 + 217 because its size cut had locked
    the prefix. Production runs with cohesion on, so both are covered."""
    from tests.unit.test_conversations_v3_engine import dinner_segments

    scaled_budgets(monkeypatch)
    monkeypatch.setenv('CONVERSATIONS_V3_STRETCH_COHESION', cohesion)
    segments = dinner_segments(lines=70)
    landed = T0 + timedelta(seconds=segments[-1]['end'])
    put_recording(strict, segments, status='in_progress', landed=landed)
    assert await run(strict, monkeypatch, landed + timedelta(seconds=30)) == 'committed'
    ((card, lines),) = visible(strict).items()
    assert len(lines) == 70
    topic = {'kind': 'conversation', 'line': '', 'people': ['Ana'], 'sections': []}
    split = [
        {'first_line': 1, 'title': 'Talk', **topic},
        {'first_line': 36, 'title': 'New', **{**topic, 'people': ['Bo']}},
    ]
    put_recording(strict, segments, status='completed', landed=landed)
    assert await run(strict, monkeypatch, landed + timedelta(minutes=10), outline_entries=split) == 'committed'
    assert visible(strict)[card] == lines


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'case', ['published_small_revised_large', 'published_large_revised_small', 'shorter_live_write', 'size_cap_off']
)
async def test_reoutline_protection_follows_what_the_card_published(strict, monkeypatch, case):
    """Round-9 review: protection is decided by the card's stored lines, not today's source revisions. A card
    published under main's budget re-outlines as on main even when its sources grow past it; one published past it
    keeps its extent even when its sources shrink; with the size cap off, main's topic cut always applies."""
    from tests.unit.test_conversations_v3_engine import dinner_segments

    scaled_budgets(monkeypatch)
    monkeypatch.setenv('CONVERSATIONS_V3_STRETCH_COHESION', 'off')
    if case == 'size_cap_off':
        monkeypatch.setenv('CONVERSATIONS_V3_TRANSCRIPT_SIZE_CAP', 'off')
    segments = dinner_segments(lines=40 if case == 'published_small_revised_large' else 70)
    landed = T0 + timedelta(seconds=segments[-1]['end'])
    put_recording(strict, segments, status='in_progress', landed=landed)
    assert await run(strict, monkeypatch, landed + timedelta(seconds=30)) == 'committed'
    ((card, lines),) = visible(strict).items()
    revised = deepcopy(segments)
    for segment in revised:
        segment['text'] = (
            ' '.join([segment['text']] * 4) if case == 'published_small_revised_large' else segment['text'][:12]
        )
    topic = {'kind': 'conversation', 'line': '', 'sections': []}
    half = len(lines) // 2 + 1
    split = [
        {'first_line': 1, 'title': 'Talk', 'people': ['Ana'], **topic},
        {'first_line': half, 'title': 'New', 'people': ['Bo'], **topic},
    ]
    if case == 'shorter_live_write':
        # Round-10 review: the shorter revision is committed while the card is still live, then the stretch ends.
        put_recording(strict, revised, status='in_progress', landed=landed + timedelta(seconds=40))
        assert await run(strict, monkeypatch, landed + timedelta(seconds=70)) == 'committed'
        assert len(visible(strict)[card]) == len(lines)
    put_recording(strict, revised, status='completed', landed=landed)
    assert await run(strict, monkeypatch, landed + timedelta(minutes=10), outline_entries=split) == 'committed'
    after = visible(strict)
    if case in ('published_large_revised_small', 'shorter_live_write'):
        assert after == {card: lines}
    else:
        assert after[card] == lines[: half - 1] and len(after) == 2  # the topic cut applies, as on main


@pytest.mark.asyncio
@pytest.mark.parametrize('fault', ['encrypt', 'decrypt'])
async def test_a_probe_only_codec_failure_keeps_main_append(strict, monkeypatch, caplog, fault):
    """Round-9/10 reviews: sidecar encryption, or the readback's decryption, fails only while the late-append probe
    runs. That is a codec fault, not capacity: the storable late speech appends to the locked card exactly as on
    main (712, not 702 + 10)."""
    from types import SimpleNamespace

    from tests.unit.test_conversations_v3_engine import dinner_segments
    from utils.conversations import speaker_grouping_storage
    from utils.conversations.v3 import locked_append

    scaled_budgets(monkeypatch)
    first = dinner_segments(lines=70, minutes=30)
    last = T0 + timedelta(seconds=first[-1]['end'])
    put_recording(strict, first, status='completed', landed=last)
    assert await run(strict, monkeypatch, last + timedelta(minutes=10)) == 'committed'
    (card,) = derived(strict)
    strict.rows[path(card['id'])].update({service.planner.CUT_FIELD: last + timedelta(seconds=280), 'manual_end': True})
    real = speaker_grouping_storage.encryption
    failing = [False]

    def encrypt(payload, uid):
        if failing[0] and fault == 'encrypt':
            raise RuntimeError('transient')
        return real.encrypt(payload, uid)

    def decrypt(payload, uid):
        if failing[0] and fault == 'decrypt':
            return payload  # an authentication failure: the plaintext comes back unchanged
        return real.decrypt(payload, uid)

    monkeypatch.setattr(speaker_grouping_storage, 'encryption', SimpleNamespace(encrypt=encrypt, decrypt=decrypt))
    overflows = locked_append.overflows

    def probe_fails(*args):
        failing[0] = True
        try:
            return overflows(*args)
        finally:
            failing[0] = False

    monkeypatch.setattr(locked_append, 'overflows', probe_fails)
    late = dinner_segments(lines=10, minutes=1)
    for index, segment in enumerate(late):
        segment.update(id=f'late-{index}', start=2.0 + 20 * index, end=2.0 + 20 * index + 15)
    put_source(
        strict,
        'r2',
        last + timedelta(seconds=1),
        late,
        status='completed',
        landed=last + timedelta(minutes=20),
        level='standard',
    )
    with caplog.at_level('INFO'):
        assert await run(strict, monkeypatch, last + timedelta(minutes=30)) == 'committed'
    assert [len(decoded(row)) for row in derived(strict)] == [80]
    assert 'v3_locked_late_append' not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize('cohesion', ['off', 'on'])
@pytest.mark.parametrize('topic_at', ['inserted', 'next'])
async def test_a_new_turn_inside_a_protected_card_gets_its_own_row(strict, monkeypatch, cohesion, topic_at):
    """Round-11 review (a published 520-line card, one distinct turn from a new recording inserted between old lines
    260 and 261, then End with a new topic at that turn or the next), at a tenth: the card keeps every published
    turn and its id, and the inserted turn gets its own row, as main does."""
    from tests.unit.test_conversations_v3_engine import dinner_segments

    scaled_budgets(monkeypatch)
    monkeypatch.setenv('CONVERSATIONS_V3_STRETCH_COHESION', cohesion)
    segments = dinner_segments(lines=52, minutes=24)
    landed = T0 + timedelta(seconds=segments[-1]['end'])
    put_recording(strict, segments, status='in_progress', landed=landed)
    assert await run(strict, monkeypatch, landed + timedelta(seconds=30)) == 'committed'
    ((card, lines),) = visible(strict).items()
    gap = segments[25]['end'] + 0.05
    turn = {'id': 'inserted', 'text': 'A distinct turn from another device.', 'start': 0.0, 'end': 0.3, 'is_user': True}
    put_source(
        strict, 'other', T0 + timedelta(seconds=gap), [turn], status='completed', landed=landed, level='standard'
    )
    first = 27 if topic_at == 'inserted' else 28  # line 27 is the inserted turn in the merged stretch
    topic = {'kind': 'conversation', 'line': '', 'sections': []}
    split = [
        {'first_line': 1, 'title': 'Talk', 'people': ['Ana'], **topic},
        {'first_line': first, 'title': 'New', 'people': ['Bo'], **topic},
    ]
    put_recording(strict, segments, status='completed', landed=landed)
    assert await run(strict, monkeypatch, landed + timedelta(minutes=10), outline_entries=split) == 'committed'
    after = visible(strict)
    assert after[card] == lines and sorted(after.values()) == sorted([lines, ['inserted']])


def production_loader(strict, monkeypatch):
    """The real ``store.load`` over the same rows StrictFirestore commits to (the lease's ``open_id``, claims and time
    queries), decoding stored rows with the production ``decode_row``."""
    backing = {}
    strict.rows = Rows(backing)
    client = MemoryQuery(backing)
    real_load, real_decode = store.load, store.decode_row

    def decode(uid, snapshot):
        row = snapshot.to_dict() if snapshot.exists else None
        if row is not None and isinstance(row.get('transcript_segments'), list):
            return {**deepcopy(row), '_v3_revision': 1}  # a test-authored source, plain as the fixture writes it
        return real_decode(uid, snapshot)

    monkeypatch.setattr(store, 'decode_row', decode)
    monkeypatch.setattr(store, 'account_deletion_blocks_user_work', lambda *a: False)
    return lambda uid, **kwargs: real_load(uid, firestore_client=client, **kwargs)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'case,cohesion',
    [('words', 'on'), ('outline', 'on'), ('outline', 'off')],
    ids=['words', 'outline-on', 'outline-off'],
)
async def test_an_open_card_revised_past_the_hard_limits_is_cut_as_main(strict, monkeypatch, case, cohesion):
    """At a twentieth, through the real ``store.load`` (the lease's ``open_id``) and ``commit_projection``. An open
    card whose rebuild is past Firestore's hard limits keeps neither its stored extent nor its outline protection: it
    is cut by main's budget and its topics.
    - words (round 14): two 250-line sources revised from 28 to 61 high-entropy words per line, same ids and times;
    - outline (round 15): two 279-line sources (36 words, 12 here) published as one open card, then completed at 53
      words with a revised outline that starts a second topic at line 280; cohesion on and off.
    Every part meets main's budget and the hard limits, the first keeps the card's id, every line is published
    once, nothing is quarantined, healthy recordings 30 s and 6 h later publish, and End settles every card with
    its processing queued. Round 16: the outline cases cut exactly as main does from the same wide card (260+19+260+19
    off, 260+19+241+38 on at full scale; main's budget is scaled to nine of a topic's twelve lines, so the tail after
    the size cut is a topic of its own, as the 19-line tail is), through End and re-arm."""
    from tests.unit.test_conversations_v3_engine import main_capped

    monkeypatch.setenv('CONVERSATIONS_V3_STRETCH_COHESION', cohesion)
    # Main's topic cuts: hard boundaries at the default gap (the sit-down join joins only inside a size part).
    monkeypatch.setenv('CONVERSATIONS_V3_SITDOWN_AT_DEFAULT', 'off')
    size_check = scaled_budgets(monkeypatch, 20, guard=True)
    written = size_guard(monkeypatch, factor=20)
    loader = production_loader(strict, monkeypatch)
    count, words = (13, (28, 61)) if case == 'words' else (12, (36, 53))
    revised = {'r': entropy_lines('a', count, words[1], 3), 'r2': entropy_lines('b', count, words[1], 4)}
    planner = service.planner
    estimate = planner._transcript_bytes  # pyright: ignore[reportPrivateUsage]
    if case == 'outline':
        main_budget = sum(estimate({'segment': line}) for line in revised['r'][:9]) + 100
        monkeypatch.setattr(planner, 'MAIN_TRANSCRIPT_BUDGET', main_budget)
        monkeypatch.setattr(planner, 'TRANSCRIPT_BUDGET', 2 * main_budget)
    a, b = entropy_lines('a', count, words[0], 1), entropy_lines('b', count, words[0], 2)
    at_b = T0 + timedelta(seconds=a[-1]['end'] + 5)
    landed = at_b + timedelta(seconds=b[-1]['end'])
    put_source(strict, 'r', T0, a, status='in_progress', landed=landed)
    put_source(strict, 'r2', at_b, b, status='in_progress', landed=landed)
    lease_path = store.leases.lease_ref(strict, UID, 'builder').path
    assert await reconcile_at(strict, monkeypatch, landed + timedelta(seconds=30), loader=loader) == 'committed'
    (card,) = derived(strict)
    assert strict.rows[lease_path]['open_id'] == card['id'] and card['status'] == 'in_progress'
    assert card.get(planner.SIZE_EXTENDED_FIELD)
    status = 'in_progress' if case == 'words' else 'completed'
    for rid, lines in revised.items():
        put_source(strict, rid, strict.rows[path(rid)]['started_at'], lines, status=status, landed=landed)
    topic = {'kind': 'conversation', 'line': '', 'people': [], 'sections': []}
    entries = [{'first_line': 1, 'title': 'Talk', **topic}]
    if case == 'outline':
        entries.append({'first_line': count + 1, 'title': 'New', **topic})
    near, later = landed + timedelta(seconds=30), T0 + timedelta(hours=6)
    # 'c' is Home-visible, with every topic of the (shared) test outline valid in it too.
    healthy = {'n': entropy_lines('n', 2, 8, 5), 'c': entropy_lines('c', 2 * count, 13, 6)}
    put_source(strict, 'n', near, healthy['n'], status='completed', landed=near, level='standard')
    put_source(strict, 'c', later, healthy['c'], status='completed', landed=later, level='standard')
    written.clear()
    now = later + timedelta(minutes=1)
    assert await reconcile_at(strict, monkeypatch, now, outline_entries=entries, loader=loader) == 'committed'
    lease = strict.rows[lease_path]
    assert not lease.get(store.SIZE_QUARANTINE_FIELD) and not lease.get('v3_blocked_reason')
    assert all(f <= size_check.HARD_FIELD_LIMIT and d <= size_check.HARD_DOCUMENT_LIMIT for f, d in written)
    rows = derived(strict)
    source = {s['id']: s for lines in revised.values() for s in lines}
    speech = {row['id']: [s['id'] for s in decoded(row) if s['id'] in source] for row in rows}
    parts = [ids for ids in speech.values() if ids]
    assert len(parts) > 1 and speech[card['id']] == parts[0]  # cut; the first part keeps the card's id
    budget = planner.MAIN_TRANSCRIPT_BUDGET
    assert all(sum(estimate({'segment': source[sid]}) for sid in ids) <= budget for ids in parts)  # main's budget
    if case == 'outline':
        at = {'r': T0, 'r2': at_b, 'n': near}
        stretch = [
            {
                'segment': s,
                'start': at[rid] + timedelta(seconds=s['start']),
                'end': at[rid] + timedelta(seconds=s['end']),
            }
            for rid, lines in (('r', revised['r']), ('r2', revised['r2']), ('n', healthy['n']))
            for s in lines
        ]
        topics = stretch[:count], stretch[count:]
        if cohesion == 'off':  # main cuts each topic's window by its budget
            expected = [part for topic in topics for part in main_capped(topic)]
        else:  # main cuts the cohesive stretch by its budget, then at the topic boundary
            boundary = stretch[count]['segment']['id']
            expected = []
            for part in main_capped(stretch):
                ids = [line['segment']['id'] for line in part]
                split = ids.index(boundary) if boundary in ids else 0
                expected.extend(piece for piece in (part[:split], part[split:]) if piece)
        expected = [[line['segment']['id'] for line in part] for part in expected]
        assert len(expected) == 4

        def partition():
            return sorted(
                ([s['id'] for s in decoded(row)] for row in derived(strict) if row['started_at'] < later),
                key=lambda ids: [s['id'] for s in stretch_ids].index(ids[0]),
            )

        stretch_ids = [line['segment'] for line in stretch]
        assert partition() == expected
    every = [s['id'] for lines in (*revised.values(), *healthy.values()) for s in lines]
    assert sorted(s['id'] for row in rows for s in decoded(row)) == sorted(every)  # each line once
    for rid in ('r', 'r2'):
        put_source(strict, rid, strict.rows[path(rid)]['started_at'], revised[rid], status='completed', landed=landed)
    end = later + timedelta(minutes=20)
    assert await reconcile_at(strict, monkeypatch, end, outline_entries=entries, loader=loader) == 'committed'
    rows = derived(strict)
    assert rows and all(row['status'] != 'in_progress' and row.get('v3_process_pending') for row in rows)
    assert not any(strict.rows[path(rid)].get('v3_pending') for rid in ('r', 'r2', 'n', 'c'))
    if case == 'outline':
        assert partition() == expected  # after End
        for rid in ('r', 'r2', 'n'):
            strict.rows[path(rid)]['v3_pending'] = True
        rearm = end + timedelta(minutes=10)
        assert await reconcile_at(strict, monkeypatch, rearm, outline_entries=entries, loader=loader) == 'committed'
        assert partition() == expected  # after re-arm


@pytest.mark.asyncio
async def test_a_large_stored_card_compares_equal_and_unchanged_rearms_write_nothing(strict, monkeypatch):
    """#26705 keeps cards whole up to twice main's estimate budget: 600 plain lines plan as two cards, and the first
    card stores ~9 KB that decode past 512 KiB, public chat's inline limit. Write equality decoded through that limit
    and failed even a self-comparison, so every unchanged re-arm rewrote it. It now compares such a card as bounded
    streams: re-arms write nothing, and a real change still writes."""
    from database import conversations
    from database.conversations_v3_write_equality import same_conversation

    monkeypatch.setenv('CONVERSATIONS_V3_TRANSCRIPT_SIZE_CAP', 'on')
    monkeypatch.setenv('CONVERSATIONS_V3_SKIP_UNCHANGED_WRITES', 'on')
    monkeypatch.setenv('CONVERSATIONS_V3_LIVE_TITLE', 'off')
    monkeypatch.setattr(conversations, '_prepare_conversation_for_write', REAL_PREPARE)
    loader = production_loader(strict, monkeypatch)
    writes = []
    original = StrictFirestoreTransaction.set

    def counted(tx, ref, row, **kwargs):
        if row.get('v3_derived'):
            writes.append(ref.id)
        return original(tx, ref, row, **kwargs)

    monkeypatch.setattr(StrictFirestoreTransaction, 'set', counted)
    filler = 'example planning practical meeting learning result ' * 30
    segments = [
        {'id': f's{i:03}', 'start': i * 10, 'end': i * 10 + 5, 'text': (f'Turn {i:03} ' + filler)[:950]}
        for i in range(600)
    ]
    landed = T0 + timedelta(seconds=6000)
    key = path('plain-recording')

    def land(lines, at):
        put_source(strict, 'plain-recording', T0, lines, status='completed', landed=at, level='standard')
        strict.rows[key] = REAL_PREPARE(strict.rows[key], UID, 'standard', allow_offload=False)

    land(segments, landed)
    for attempt in range(3):
        if attempt:
            strict.rows[key].update(v3_pending=True, v3_pending_since=landed)
        writes.clear()
        now = landed + timedelta(minutes=10 + attempt)
        assert await reconcile_at(strict, monkeypatch, now, loader=loader) == 'committed'
        assert not strict.rows[key].get('v3_pending')
        rows = derived(strict)
        lines = [len(decoded(row)) for row in rows]
        assert sum(lines) == 600 and len(rows) == 2
        assert len(zlib.decompress(rows[0]['transcript_segments'])) > 512 * 1024  # past public chat's inline limit
        assert writes == ([] if attempt else [row['id'] for row in rows])
        assert [row['sync_content_revision'] for row in rows] == [1, 1]
    assert all(same_conversation(UID, row, row) for row in rows)
    late = {'id': 's600', 'start': 5996, 'end': 5999, 'text': 'Turn 600 example result late'}
    land([*segments, late], landed + timedelta(minutes=13))  # a real change: a late turn the locked card appends
    writes.clear()
    assert await reconcile_at(strict, monkeypatch, landed + timedelta(minutes=14), loader=loader) == 'committed'
    rows = derived(strict)
    changed = [row for row in rows if any(line['id'] == 's600' for line in decoded(row))]
    assert len(changed) == 1 and writes == [changed[0]['id']]  # it is written; the unchanged cards are not


def degraded_sources(strict, sources, per_source, words, step, rng, status='in_progress', shadow=False):
    """Sources whose lines carry device-sync placements (scope ``sync:<id>``) that only per-segment sidecars keep, so
    a row joining them loses that evidence to the codec's capacity. Returns the landing instant."""
    vocab = ['example', 'planning', 'practical', 'result', 'meeting', 'learning', 'analysis', 'shipping']
    landed = T0 + timedelta(seconds=len(sources) * per_source * step)
    for index, rid in enumerate(sources):
        segments = [
            {
                'id': f'{rid}-{i}',
                'start': i * step,
                'end': (i + 1) * step - 1,
                'text': ' '.join(rng.choices(vocab, k=words)),
                'speaker': 'SPEAKER_00',
                'speaker_id': 0,
                'is_user': True,
                'person_id': 'synthetic-person',
                'provider_speaker': {'provider': 'soniox', 'id': 0, 'scope': f'sync:{rid}-{i}', 'timing_store': 'sync'},
                **({'speaker_grouping_shadow': {'incumbent': 'example'}} if shadow else {}),
            }
            for i in range(per_source)
        ]
        put_source(
            strict,
            rid,
            T0 + timedelta(seconds=index * per_source * step),
            segments,
            status=status,
            landed=landed,
        )
        strict.rows[path(rid)] = REAL_PREPARE(strict.rows[path(rid)], UID, 'standard', allow_offload=False)
    return landed


def count_derived_writes(monkeypatch):
    writes = []
    original = StrictFirestoreTransaction.set

    def counted(tx, ref, row, **kwargs):
        if row.get('v3_derived'):
            writes.append(ref.id)
        return original(tx, ref, row, **kwargs)

    monkeypatch.setattr(StrictFirestoreTransaction, 'set', counted)
    return writes


def size_cap_env(monkeypatch):
    from database import conversations

    monkeypatch.setenv('CONVERSATIONS_V3_TRANSCRIPT_SIZE_CAP', 'on')
    monkeypatch.setenv('CONVERSATIONS_V3_SKIP_UNCHANGED_WRITES', 'on')
    monkeypatch.setenv('CONVERSATIONS_V3_LIVE_TITLE', 'off')
    monkeypatch.setattr(conversations, '_prepare_conversation_for_write', REAL_PREPARE)


@pytest.mark.asyncio
async def test_a_degraded_row_keeps_its_revision_until_its_content_changes(strict, monkeypatch):
    """#26786 round 1: one row joining 560 device-sync lines stores without their placements (main's writer bytes).
    Re-arms with identical sources keep revision 1 and write nothing (the planner's comparison saw the dropped evidence
    as a change: 1 -> 2 -> 3, one derived write each); a real change of one line still bumps it and writes."""
    size_cap_env(monkeypatch)
    loader = production_loader(strict, monkeypatch)
    writes = count_derived_writes(monkeypatch)
    sources = ('a', 'b', 'c', 'd')
    landed = degraded_sources(strict, sources, 140, 20, 4, random.Random(26786))  # main keeps it one row too
    assert await reconcile_at(strict, monkeypatch, landed + timedelta(seconds=20), loader=loader) == 'committed'
    (card,) = derived(strict)
    assert len(decoded(card)) == 560 and sum(placements_of([card])) == 0 and card['sync_content_revision'] == 1
    for j in (1, 2):
        writes.clear()
        for rid in sources:
            strict.rows[path(rid)]['v3_pending'] = True
        assert (
            await reconcile_at(strict, monkeypatch, landed + timedelta(seconds=20 + 20 * j), loader=loader)
            == 'committed'
        )
        (card,) = derived(strict)
        assert card['sync_content_revision'] == 1 and writes == []
    source = strict.rows[path('d')]
    lines = decoded(source)
    lines[-1]['text'] = 'example result changed'
    put_source(strict, 'd', source['started_at'], lines, status='in_progress', landed=landed)
    writes.clear()
    assert await reconcile_at(strict, monkeypatch, landed + timedelta(seconds=80), loader=loader) == 'committed'
    (card,) = derived(strict)
    assert card['sync_content_revision'] == 2 and writes == [card['id']]
    assert decoded(card)[-1]['text'] == 'example result changed'


@pytest.mark.asyncio
async def test_a_degraded_row_past_the_bounded_read_limits_keeps_main_cuts(strict, monkeypatch):
    """#26786 round 1: a 271-line row within the soft limits decoded to 541,205 B, past the bounded reader's 512 KiB:
    shared chat rejected it and v3 write equality rewrote it on every unchanged re-arm. Such a row keeps main's cuts,
    every card resolves through the bounded reader, and unchanged re-arms write nothing."""
    from database import conversations
    from database.conversations_v3_write_equality import same_conversation

    size_cap_env(monkeypatch)
    loader = production_loader(strict, monkeypatch)
    writes = count_derived_writes(monkeypatch)
    sources = ('a', 'b')
    landed = degraded_sources(strict, sources, 150, 214, 26, random.Random(26786))
    for j in range(3):
        writes.clear()
        if j:
            for rid in sources:
                strict.rows[path(rid)]['v3_pending'] = True
        assert (
            await reconcile_at(strict, monkeypatch, landed + timedelta(seconds=20 + 20 * j), loader=loader)
            == 'committed'
        )
        cards = derived(strict)
        assert len(cards) > 2 and sum(len(decoded(card)) for card in cards) == 300
        for card in cards:
            conversations._decode_public_transcript_segments_bounded(  # pyright: ignore[reportPrivateUsage]
                UID,
                card['transcript_segments'],
                compressed=card.get('transcript_segments_compressed') is True,
                retain_anchors=True,
            )
            assert same_conversation(UID, card, card)
        if j:
            assert writes == []


def bounded_readable(card):
    from database import conversations

    try:
        conversations._decode_public_transcript_segments_bounded(  # pyright: ignore[reportPrivateUsage]
            UID,
            card['transcript_segments'],
            compressed=card.get('transcript_segments_compressed') is True,
            retain_anchors=True,
        )
    except ValueError:
        return False
    return True


@pytest.mark.asyncio
async def test_late_speech_in_a_locked_cards_claims_stays_within_the_bounded_reader(strict, monkeypatch):
    """#26786 round 2: a 560-line degraded card decoding to 451 KB was admitted whole; after it locked, 120 late turns
    inside its claims grew it (as main appends) to 680 lines and 573 KB decoded, past the bounded reader's 512 KiB:
    shared chat rejected it and every unchanged re-arm rewrote it. A degraded row is admitted only within the soft
    share of the bounded reader, so this stretch takes main's cuts (286 + 394 after the late speech, as main), every
    card stays readable, and unchanged re-arms write nothing."""
    from database import conversations
    from database.conversations_v3_write_equality import same_conversation

    size_cap_env(monkeypatch)
    loader = production_loader(strict, monkeypatch)
    writes = count_derived_writes(monkeypatch)
    rng = random.Random(26786)
    sources = ('a', 'b', 'c', 'd')
    landed = degraded_sources(strict, sources, 140, 76, 4, rng, status='completed', shadow=True)
    vocab = ['example', 'planning', 'practical', 'result', 'meeting', 'learning', 'analysis', 'shipping']
    for j in range(4):
        writes.clear()
        if j:
            for rid in sources:
                strict.rows[path(rid)].update(v3_pending=True, v3_pending_since=landed)
        if j == 1:  # late turns inside d's audio, which the first card already claims
            old = strict.rows[path('d')]
            segments = conversations.prepare_conversation_for_read(old, UID)['transcript_segments']
            segments += [
                {
                    'id': f'd-late-{i}',
                    'start': i * 4 + 3.1,
                    'end': i * 4 + 3.9,
                    'text': ' '.join(rng.choices(vocab, k=100)),
                    'speaker': 'SPEAKER_00',
                    'speaker_id': 0,
                    'is_user': True,
                    'person_id': 'synthetic-person',
                }
                for i in range(120)
            ]
            segments.sort(key=lambda segment: segment['start'])
            put_source(
                strict, 'd', old['started_at'], segments, status='completed', landed=landed + timedelta(minutes=11)
            )
            strict.rows[path('d')] = REAL_PREPARE(strict.rows[path('d')], UID, 'standard', allow_offload=False)
        now = landed + timedelta(minutes=10 + j)
        assert await reconcile_at(strict, monkeypatch, now, loader=loader) == 'committed'
        cards = derived(strict)
        assert [len(decoded(card)) for card in cards] == ([286, 274] if j == 0 else [286, 394])  # main's cards
        assert all(bounded_readable(card) and same_conversation(UID, card, card) for card in cards)
        if j > 1:
            assert writes == []


@pytest.mark.asyncio
async def test_a_kept_whole_card_grown_by_late_speech_stays_readable(strict, monkeypatch):
    """#26786 round 3: a 480-line degraded card admitted whole (main keeps it one row too) locks; 120 late turns inside
    its claim on recording a grow it, as main appends, past public chat's inline 512 KiB decoded. Write equality
    compares within what the writer stores (#26787): the card compares equal to itself and unchanged re-arms write
    nothing."""
    from database import conversations
    from database.conversations_v3_write_equality import same_conversation

    size_cap_env(monkeypatch)
    loader = production_loader(strict, monkeypatch)
    writes = count_derived_writes(monkeypatch)
    rng = random.Random(26786)
    sources = ('a', 'b', 'c', 'd')
    landed = degraded_sources(strict, sources, 120, 20, 4, rng, status='completed', shadow=True)  # one row on main too
    vocab = ['example', 'planning', 'practical', 'result', 'meeting', 'learning', 'analysis', 'shipping']
    for j in range(4):
        writes.clear()
        if j:
            for rid in sources:
                strict.rows[path(rid)].update(v3_pending=True, v3_pending_since=landed)
        if j == 1:
            old = strict.rows[path('a')]
            segments = conversations.prepare_conversation_for_read(old, UID)['transcript_segments']
            segments += [
                {
                    'id': f'a-late-{i}',
                    'start': i * 4 + 3.1,
                    'end': i * 4 + 3.9,
                    'text': ' '.join(rng.choices(vocab, k=600)),
                    'speaker': 'SPEAKER_00',
                    'speaker_id': 0,
                    'is_user': True,
                    'person_id': 'synthetic-person',
                }
                for i in range(120)
            ]
            segments.sort(key=lambda segment: segment['start'])
            late = landed + timedelta(minutes=11)
            put_source(strict, 'a', old['started_at'], segments, status='completed', landed=late)
            strict.rows[path('a')] = REAL_PREPARE(strict.rows[path('a')], UID, 'standard', allow_offload=False)
        assert await reconcile_at(strict, monkeypatch, landed + timedelta(minutes=10 + j), loader=loader) == 'committed'
        (card,) = derived(strict)
        assert len(decoded(card)) == (480 if j == 0 else 600)
        assert same_conversation(UID, card, card)
        if j > 1:
            assert writes == [] and card['sync_content_revision'] == 2
    assert len(json.dumps(decoded(card)).encode()) > 512 * 1024  # past public chat's inline limit


@pytest.mark.asyncio
async def test_a_whole_card_never_keeps_fewer_placements_than_main(strict, monkeypatch):
    """#26786 round 5: 560 lines where a, b and d carry device-sync placements and c none. Main cuts 388 + 172 and the
    172-line card keeps d's 140 placements (under the sidecar capacity); one whole card keeps none. When main's cut
    keeps more placements, the stretch takes main's cut."""
    size_cap_env(monkeypatch)
    loader = production_loader(strict, monkeypatch)
    rng = random.Random(26786)
    vocab = ['example', 'planning', 'practical', 'result', 'meeting', 'learning', 'analysis', 'shipping']
    sources = ('a', 'b', 'c', 'd')
    landed = T0 + timedelta(seconds=4 * 140 * 4)
    for index, rid in enumerate(sources):
        segments = [
            {
                'id': f'{rid}-{i}',
                'start': i * 4,
                'end': i * 4 + 3,
                'text': ' '.join(rng.choices(vocab, k=50)),
                'speaker': 'SPEAKER_00',
                'speaker_id': 0,
                'is_user': True,
                'person_id': 'synthetic-person',
                **(
                    {
                        'provider_speaker': {
                            'provider': 'soniox',
                            'id': 0,
                            'scope': f'sync:{rid}-{i}',
                            'timing_store': 'sync',
                        },
                        'speaker_grouping_shadow': {'incumbent': 'example'},
                    }
                    if rid != 'c'
                    else {}
                ),
            }
            for i in range(140)
        ]
        put_source(
            strict,
            rid,
            T0 + timedelta(seconds=index * 560),
            segments,
            status='in_progress',
            landed=landed,
            level='standard',
        )
        strict.rows[path(rid)] = REAL_PREPARE(strict.rows[path(rid)], UID, 'standard', allow_offload=False)
    assert await reconcile_at(strict, monkeypatch, landed + timedelta(seconds=20), loader=loader) == 'committed'
    cards = derived(strict)
    assert len(cards) == 2 and len(decoded(cards[1])) < 256  # main's cut (review: 388 + 172)
    assert [sum(placements_of([card])) for card in cards] == [0, 140]
    assert (
        sum(
            (s['speaker'], s['speaker_id'], s['is_user'], s['person_id']) == ('SPEAKER_00', 0, True, 'synthetic-person')
            for card in cards
            for s in decoded(card)
        )
        == 560
    )


def shared_chat_segments(row):
    """The segments the production shared-chat lookup resolves for ``row`` shared, or None when it refuses."""
    from database import conversations
    from utils.conversations.shared_chat import SharedConversationUnavailable, resolve_shared_public_conversation

    snapshot = SimpleNamespace(exists=True, to_dict=lambda: {**row, 'visibility': 'shared'})
    doc = SimpleNamespace(get=lambda **kwargs: snapshot)
    collection = SimpleNamespace(document=lambda key: doc)
    doc.collection = lambda name: collection
    client = SimpleNamespace(collection=lambda name: collection)
    try:
        return resolve_shared_public_conversation(
            row['id'],
            owner_lookup=lambda cid: UID,
            conversation_lookup=lambda uid, cid: conversations.get_public_shared_conversation_bounded(
                uid, cid, firestore_client=client
            ),
        ).conversation['transcript_segments']
    except SharedConversationUnavailable:
        return None


@pytest.mark.asyncio
async def test_shared_chat_reads_a_grown_whole_card_to_its_limits(strict, monkeypatch):
    """#26786 round 6: seven device-sync sources (784 lines) kept as one card; 112 late 320-word turns inside its
    claim on a grow it, as main appends, to 896 lines past public chat's inline 512 KiB decoded. Shared chat refused
    it (HTTP 404). Its bounded read now returns the card's leading segments that fit the inline limits."""
    from database import conversations

    size_cap_env(monkeypatch)
    loader = production_loader(strict, monkeypatch)
    rng = random.Random(26786)
    sources = tuple('abcdefg')
    landed = degraded_sources(strict, sources, 112, 20, 4, rng, status='completed', shadow=True)
    vocab = ['example', 'planning', 'practical', 'result', 'meeting', 'learning', 'analysis', 'shipping']
    assert await reconcile_at(strict, monkeypatch, landed + timedelta(minutes=10), loader=loader) == 'committed'
    assert [len(decoded(card)) for card in derived(strict)] == [784]
    old = strict.rows[path('a')]
    segments = conversations.prepare_conversation_for_read(old, UID)['transcript_segments']
    segments += [
        {
            'id': f'a-late-{i}',
            'start': i * 4 + 3.1,
            'end': i * 4 + 3.9,
            'text': ' '.join(rng.choices(vocab, k=320)),
            'speaker': 'SPEAKER_00',
            'speaker_id': 0,
            'is_user': True,
            'person_id': 'synthetic-person',
        }
        for i in range(112)
    ]
    segments.sort(key=lambda segment: segment['start'])
    put_source(strict, 'a', old['started_at'], segments, status='completed', landed=landed + timedelta(minutes=11))
    strict.rows[path('a')] = REAL_PREPARE(strict.rows[path('a')], UID, 'standard', allow_offload=False)
    for rid in sources:
        strict.rows[path(rid)].update(v3_pending=True, v3_pending_since=landed)
    assert await reconcile_at(strict, monkeypatch, landed + timedelta(minutes=12), loader=loader) == 'committed'
    (card,) = derived(strict)
    lines = decoded(card)
    assert len(lines) == 896 and len(json.dumps(lines).encode()) > 512 * 1024
    shared = shared_chat_segments(card)
    assert shared is not None and 0 < len(shared) < 896
    assert [segment['text'] for segment in shared] == [line['text'] for line in lines[: len(shared)]]
