"""Go Batch uploads of v3 owners feed the v3 builder as Python's projection does (SCA-10339).

``tests/fixtures/go_v3_upload_rows.json`` holds the row both writers must store. Go checks it in
``backend-go/internal/adapters/batchconv/session_v3_test.go``.
"""

import asyncio
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from database import conversation_finalization_jobs as finalization_jobs
from database import conversations as conversations_db
from database import conversations_v3 as store
from routers import enrichment as enrichment_route
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_batch_pipeline_projection_donor_dedupe import batch_projection  # noqa: F401
from tests.unit.test_conversations_v3_review import builder, source  # noqa: F401
from tests.unit.test_reliability_experiment_outline_keep_stored import passes  # noqa: F401
from utils import app_integrations
from utils.batch_pipeline import go_session, go_usage
from utils.conversations import home_step
from utils.conversations.v3 import memory, policy, service, summary, triggers

UID = 'synthetic-owner'
CASES = json.loads((Path(__file__).parents[1] / 'fixtures/go_v3_upload_rows.json').read_text())
LIVE_LINE = 'We should move the planning meeting to Thursday because the venue is booked on Wednesday.'


@pytest.fixture(autouse=True)
def no_other_recordings(monkeypatch):
    monkeypatch.setattr(service.recording_intervals, 'evidence', lambda *a, **kw: {})


@pytest.mark.parametrize('name', sorted(CASES))
def test_python_projection_stores_the_shared_row(batch_projection, monkeypatch, name):  # noqa: F811
    case, lane = CASES[name], batch_projection
    monkeypatch.setattr(triggers, 'conversations_v3_enabled', lambda uid: True)
    monkeypatch.setattr(triggers, 'v3_intake_held_out', lambda uid: False)
    monkeypatch.setattr(triggers, 'changed', Mock())
    monkeypatch.setattr(conversations_db, 'get_closest_fenced_conversation_to_timestamps', lambda *a: None)
    lane.projector.clock = lambda: lane.work.capture_at + case['age_seconds']
    # Python records only distrust: a trusted clock is an absent field.
    trust = 'untrusted' if case['capture_time_trust'] == 'untrusted' else None
    work = replace(lane.work, capture_time_trust=trust, requires_compute_admission=False)
    # A recording nothing else holds: no other card, target, session or lineage to join.
    for cid in ('live', 'donor'):
        del lane.client.rows[('users', 'u', 'conversations', cid)]
    monkeypatch.setenv('SYNC_LINEAGE_RESOLVE_ENABLED', 'false')
    lane.context.update(conversation_id=None, recording_session_id=None)
    lane.client.rows[(f'{lane.namespace}_jobs', 'segment')].update(
        work.to_dict(), projection_binding=asdict(replace(lane.binding, target_conversation_id=None))
    )
    lane.projector.project('segment')
    receipt = lane.client.rows[(f'{lane.namespace}_results', 'segment')]['projection']
    row = lane.client.rows[('users', 'u', 'conversations', receipt['conversation_id'])]
    assert receipt['created']
    assert {key: row.get(key) for key in case['row']} == case['row']
    assert (row['recorded_start'], row['recorded_end']) == (row['started_at'], row['finished_at'])
    assert row['v3_pending_since'] and row['v3_speech_landed_at'] and row['arrival_at']


def _go_row(name, started, *lines, **extra):
    """The row Go stores: the shared stamps plus the session's own words."""
    segments = [
        {'id': f'go-{i}', 'text': text, 'start': a, 'end': b, 'speaker': 'SPEAKER_00', 'speaker_id_scope': scope}
        for i, (a, b, text, scope) in enumerate(lines)
    ]
    end = started + timedelta(seconds=max(line[1] for line in lines))
    return {
        'id': 'go',
        'source': 'omi',
        'sync_batch_session_id': 'go',
        'started_at': started,
        'finished_at': end,
        'recorded_start': started,
        'recorded_end': end,
        'v3_speech_landed_at': end,
        'v3_pending_since': end,
        'sync_content_revision': 1,
        **CASES[name]['row'],
        'transcript_segments': segments,
        **extra,
    }


def _python_row(row):
    """The same upload as Python stores it: the shared row without Go's binding."""
    return {key: value for key, value in row.items() if key != 'sync_batch_session_id'}


def _seen(cards):
    """What an owner can tell apart about a list of cards."""
    keys = ('id', 'v3_recording_ids', 'status', 'home_hidden', 'recording', 'v3_process_pending')
    return [{**{key: card.get(key) for key in keys}, 'text': _text(card)} for card in cards]


def _text(card):
    return ' '.join(segment['text'] for segment in card['transcript_segments'])


@pytest.mark.asyncio
async def test_an_upload_beside_a_live_recording_gives_the_card_python_gives(passes):  # noqa: F811
    run, _, _ = passes
    started = datetime.now(timezone.utc) - timedelta(hours=2)
    live = source(
        'live',
        started_at=started - timedelta(seconds=3),
        finished_at=started + timedelta(seconds=6),
        transcript_segments=[{'text': LIVE_LINE, 'start': 0, 'end': 9, 'speaker_id_scope': 'socket:0'}],
    )
    upload = _go_row(
        'fresh',
        started,
        (0.2, 6.1, LIVE_LINE, 'final:batch:a'),
        (20, 26, 'Can you call the caterer before lunch and confirm the number of guests?', 'final:batch:b'),
    )
    cards = (await run({'live': live, 'go': upload}))[4]
    (card,) = cards
    assert sorted(card['v3_recording_ids']) == ['go', 'live'] and card['v3_derived'] and card['v3_process_pending']
    assert _text(card).count('planning meeting') == 1 and 'call the caterer' in _text(card)
    # The source stays off Home. Its card is what the owner sees.
    assert not card.get('recording') and home_step.classify(card) != home_step.NOISE
    assert _seen(cards) == _seen((await run({'live': live, 'go': _python_row(upload)}))[4])


@pytest.mark.asyncio
async def test_late_words_reach_the_cards_python_gives_and_a_repeated_publish_changes_nothing(passes):  # noqa: F811
    run, prompts, _ = passes
    started = datetime.now(timezone.utc) - timedelta(hours=2)
    first = (0, 60, 'first planning words ' * 40, 'final:batch:a')
    upload = _go_row('fresh', started, first)
    (card,) = (await run({'go': upload}))[4]
    existing = {card['id']: {**card, 'v3_process_pending': False, 'v3_notes_written': True}}

    (repeated,) = (await run({'go': upload}, existing=existing))[4]
    assert repeated['id'] == card['id'] and not repeated.get('v3_process_pending') and len(prompts) == 1

    late = _go_row('fresh', started, first, (70, 130, 'late words about the budget ' * 30, 'final:batch:b'))
    cards = (await run({'go': late}, existing=existing))[4]
    (landed,) = [row for row in cards if 'budget' in _text(row)]
    assert landed['v3_process_pending'] and card['id'] in {row['id'] for row in cards}
    assert _seen(cards) == _seen((await run({'go': _python_row(late)}, existing=existing))[4])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'name,age,loud', [('fresh', timedelta(hours=2), True), ('over_72_hours', timedelta(days=4), False)]
)
async def test_the_card_of_an_upload_over_three_days_old_reaches_nobody(
    passes, monkeypatch, name, age, loud
):  # noqa: F811
    """No notes, tasks, push, app or webhook for it (recording_part_intake sends old speech only because of this)."""
    run, prompts, _ = passes
    words = (0, 60, 'planning words of the meeting ' * 40, 'final:batch:a')
    (card,) = (await run({'go': _go_row(name, datetime.now(timezone.utc) - age, words)}))[4]
    assert 'planning words' in _text(card) and not card.get('recording')
    # Notes come first: tasks, the push and the created delivery all follow from them.
    assert bool(card.get('v3_process_pending')) is loud
    assert summary.summary_eligible(card) is loud
    assert not loud or prompts
    done = {**card, 'status': 'completed', 'v3_notes_written': True}
    assert policy.created_eligible(done) is loud

    extract, asked = Mock(), Mock(return_value=True)
    monkeypatch.setattr(memory, 'extract_memories', extract)
    monkeypatch.setattr(app_integrations, 'account_deletion_blocks_user_work', asked)
    if not loud:
        memory._extract(UID, card['id'], done)
    delivered = SimpleNamespace(discarded=False, is_locked=False, processing_tier=card.get('processing_tier'))
    assert await app_integrations.trigger_external_integrations(UID, delivered) == []
    extract.assert_not_called()
    assert asked.called is loud  # the first step of a delivery


@pytest.mark.asyncio
async def test_rescued_words_inside_a_finished_card_change_only_its_transcript(passes):  # noqa: F811
    """Go adds rescued words to a live recording only inside one finished card (``rules.TakesRescuedWords``)."""
    run, _, _ = passes
    started = datetime.now(timezone.utc) - timedelta(days=3)

    def live(*lines, **extra):
        end = started + timedelta(seconds=130)
        segments = [{'id': f'l-{a}', 'text': text, 'start': a, 'end': b} for a, b, text in lines]
        return source('live', started_at=started, finished_at=end, transcript_segments=segments, **extra)

    first, last = (0, 40, 'first planning words ' * 40), (100, 130, 'last planning words ' * 40)
    (card,) = (await run({'live': live(first, last)}))[4]
    claims = [{'conversation_id': card['id'], **claim} for claim in card['_v3_claims']['live']]
    assert claims == [{'conversation_id': card['id'], 'start': card['started_at'], 'end': card['finished_at']}]
    settled = {'v3_process_pending': False, 'v3_notes_written': True, 'v3_created_pending': False}
    existing = {card['id']: {**card, **settled, 'structured': {'title': 'Venue plans', 'overview': 'Kept.'}}}

    inside = (60, 80, 'rescued words about the budget ' * 60)
    (landed,) = (await run({'live': live(first, inside, last, claims=claims)}, existing=existing))[4]
    assert landed['id'] == card['id'] and 'budget' in _text(landed)
    assert not any(landed.get(key) for key in ('v3_process_pending', 'v3_created_pending', 'v3_memory_pending'))
    assert landed['structured']['title'] == 'Venue plans' and not landed.get('v3_rewrites')
    assert landed['status'] == card['status'] and not landed.get('home_hidden')

    # Without Go's check, the same words past the card would start a conversation.
    outside = (900, 960, 'rescued words about the budget ' * 60)
    rows = (await run({'live': live(first, last, outside, claims=claims)}, existing=existing))[4]
    assert [row for row in rows if row['id'] != card['id'] and 'budget' in _text(row)]


@pytest.mark.asyncio
async def test_an_upload_over_72_hours_old_makes_no_model_call(passes, monkeypatch):  # noqa: F811
    run, prompts, _ = passes
    paid = Mock(side_effect=AssertionError('paid call'))
    monkeypatch.setattr(service.models, 'background_outline', paid)
    monkeypatch.setattr(service.models, 'live_title', paid)
    started = datetime.now(timezone.utc) - timedelta(hours=100)
    row = _go_row('over_72_hours', started, (0, 60, 'old planning words ' * 60, 'final:batch:a'))
    (card,) = (await run({'go': row}))[4]
    assert not prompts and card['processing_tier'] == 'historical' and card['status'] == 'completed'
    assert not any(card.get(key) for key in ('v3_process_pending', 'v3_memory_pending', 'v3_created_pending'))


@pytest.mark.parametrize('enabled,held_out,expected', [(True, False, True), (True, True, False), (False, False, False)])
def test_only_owners_python_admits_send_the_verdict(monkeypatch, enabled, held_out, expected):
    monkeypatch.setattr(triggers, 'conversations_v3_enabled', lambda uid: enabled)
    monkeypatch.setattr(triggers, 'v3_intake_held_out', lambda uid: held_out)
    assert triggers.admits_new(UID, {'source': 'omi'}) is expected
    row = {'source': 'omi', 'structured': {'title': 'Recording'}}
    triggers.mark_new(UID, row)
    assert (row.get('recording') is True) is expected


def test_an_oversized_place_never_costs_the_verdict():
    upload = go_session.Upload(UID)
    accepted = {'hold_accepted_at': '2026-12-01T09:30:00+00:00'}
    upload.bind_capture({'v3': True, **accepted, 'geolocation': {'address': 'x' * 5000}})
    assert json.loads(upload._capture) == {'v3': True, **accepted}
    upload.close()


def test_the_crash_sweep_reads_only_processing_rows():
    # A stamped row is stored completed from its first write, so this query never returns it.
    asked = []

    class Query:
        def collection_group(self, _name):
            return self

        def where(self, *, filter):
            asked.append((filter.field_path, filter.op_string, filter.value))
            return self

        def limit(self, _size):
            return self

        def stream(self):
            return iter(())

    finalization_jobs.get_stale_processing_orphan_candidates(stale_after=timedelta(hours=1), firestore_client=Query())
    assert asked == [('status', '==', 'processing')]
    assert {case['row']['status'] for case in CASES.values()} == {'completed'}


@pytest.fixture
def wake(monkeypatch):
    app = FastAPI()
    app.include_router(enrichment_route.router)
    app.dependency_overrides[enrichment_route.verify_enrichment_task] = lambda: 0
    changed = Mock()
    monkeypatch.setattr(triggers, 'changed', changed)
    monkeypatch.setattr(enrichment_route.reprocess, 'owns_runtime', lambda: True)
    publish = Mock()
    monkeypatch.setattr(go_usage, 'publish_owner', publish)
    return SimpleNamespace(client=TestClient(app), changed=changed, publish=publish, monkeypatch=monkeypatch)


def test_go_wake_runs_the_builder_trigger_python_uses(wake):
    body = {'kind': 'v3_wake', 'uid': UID, 'conversation_id': 'go'}
    response = wake.client.post('/v2/enrichment/run', json=body)
    assert (response.status_code, response.json()) == (200, {'status': 'woken'})
    assert wake.changed.call_args.args == (UID, 'go')
    wake.publish.assert_called_once_with(UID)  # no summary delivery follows to settle the usage
    for bad in ({**body, 'uid': None}, {**body, 'conversation_id': 'a/b'}, {'kind': 'v3_wake'}):
        assert wake.client.post('/v2/enrichment/run', json=bad).status_code == 400
    wake.monkeypatch.setattr(enrichment_route.reprocess, 'owns_runtime', lambda: False)
    assert wake.client.post('/v2/enrichment/run', json=body).json() == {'status': 'foreign_runtime'}
    assert wake.changed.call_count == 1


@pytest.mark.parametrize('bound,go_runs', [(True, True), (True, False), (False, True), (False, False)])
def test_erasing_a_source_also_tells_go(monkeypatch, bound, go_runs):
    strict = StrictFirestore()
    monkeypatch.setattr(
        store.go_conversation_purge, 'workerd_url', lambda: 'https://workerd.invalid' if go_runs else ''
    )
    monkeypatch.setattr(store, 'get_firestore_client', lambda: strict)
    row = {'recording': True, 'status': 'completed', 'claims': [], 'v3_audio_purge_pending': True}
    strict.rows[('users', UID, 'conversations', 'go')] = {**row, **({'sync_batch_session_id': 'go'} if bound else {})}
    assert store.claim_audio_purge(UID, 'go', go_closed={'go'}, firestore_client=strict)
    notices = [value for value in strict.rows.values() if value.get('go_owner')]
    assert [(n['go_owner'], n['conversation_id']) for n in notices] == ([(UID, 'go')] if bound or go_runs else [])


@pytest.mark.parametrize(
    'end,go_runs,told', [('go', True, ['go', 'python']), ('other', True, ['go']), ('go', False, [])]
)
def test_erasing_a_recording_tells_go_about_every_row_that_ends_at_it(monkeypatch, end, go_runs, told):
    strict = StrictFirestore()
    monkeypatch.setattr(
        store.go_conversation_purge, 'workerd_url', lambda: 'https://workerd.invalid' if go_runs else ''
    )
    recording, merged = (('users', UID, 'conversations', cid) for cid in ('go', 'python'))
    strict.rows[recording] = {
        'recording': True,
        'status': 'completed',
        'claims': [],
        'v3_audio_purge_pending': True,
        'sync_merged_from': ['python'],
    }
    strict.rows[merged] = {'deleted': True, 'sync_merged_into': end}
    strict.rows[('users', UID, 'conversations', 'other')] = {'status': 'completed'}
    asked = store.go_purge_sources(UID, 'go', firestore_client=strict)
    claim = store.claim_audio_purge(UID, 'go', go_closed=asked, firestore_client=strict)
    assert sorted(asked) == sorted(n['conversation_id'] for n in strict.rows.values() if n.get('go_owner')) == told
    # Nothing proves that Go saved audio under it, so its own is left alone.
    assert claim and claim.go_source_ids == () and 'v3_audio_erased' not in strict.rows[merged]
