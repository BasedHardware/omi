"""A safety WAL bound to its live row re-appends speech that live already transcribed.

Timing and line breaks mirror a local-stack pendant capture (2026-11-28); the text is synthetic with the
same word overlap. Live STT and sync STT segment the same 33 s differently, so the sync lines straddle,
cut short or extend the live lines. The first tests drive the production assignment transaction and
record what reaches the stored transcript (every sync line, by design of intake); the projection tests
show what the v3 conversation holds once ``outline.stretches`` hides the repeat (``sync_repeats``).
"""

from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

T = 1000.0
LIVE = [
    (
        0.00,
        7.28,
        "Hey hey how is it going? I'm going to do some reading and we're going to look at this garden plan for a while.",
    ),
    (
        12.34,
        22.46,
        "The north bed is made to just Hold the tomatoes. It's not just the shade of the fence that makes this "
        "some of the worst soil in the yard.",
    ),
    (24.79, 29.72, "It's also the clay that sits in the middle of the bed. Take the corner patch."),
]
SYNC = [
    (0.39, 3.10, "Hey, hey, how is it going? I'm going to do some re"),
    (2.99, 13.01, "Reading and we're going to look at this garden plan for a while. The north bed is mint."),
    (
        14.79,
        22.09,
        "Hold the tomatoes. It's not just the shade of the fence that makes this some of the worst soil in the yard.",
    ),
    (
        25.32,
        32.97,
        "It's also the clay that sits in the middle of the bed. Take the corner patch. "
        "Along the edge of the brick path",
    ),
]
# Speech only the safety copy heard: the live stream had ended.
ONLY_IN_COPY = 'Along the edge of the brick path'


@pytest.fixture(scope='module', autouse=True)
def dependencies():
    from utils.sync import assignment
    from database import conversations


@pytest.fixture
def cohort_from_env(monkeypatch):
    """Firestore cohort field absent: membership falls back to the env allowlist, as in serving."""
    from config import rollout_cohorts as policy

    monkeypatch.setattr(
        policy,
        '_membership_resolver',
        lambda uid, name, legacy_members=None, legacy_all=False: policy.legacy_membership(
            uid, name, legacy_members=legacy_members, legacy_all=legacy_all
        ),
    )


def row(cid, segments, **extra):
    return dict(
        id=cid,
        source='omi',
        client_device_id='synthetic-device',
        status='in_progress',
        discarded=False,
        has_content=True,
        started_at=datetime.fromtimestamp(T, timezone.utc),
        finished_at=datetime.fromtimestamp(T + 35, timezone.utc),
        recorded_start=datetime.fromtimestamp(T, timezone.utc),
        recorded_end=datetime.fromtimestamp(T + 35, timezone.utc),
        capture_evidence={'capture_root': 'capture-a', 'channel': 'mono', 'clock_epoch': '0'},
        transcript_segments=segments,
        **extra,
    )


def lines(spec, scope):
    return [
        dict(
            id=f'{scope}-{index}',
            start=start,
            end=end,
            text=text,
            speaker='SPEAKER_0',
            speaker_id=0,
            is_user=False,
            person_id=None,
            speaker_id_scope=scope,
        )
        for index, (start, end, text) in enumerate(spec)
    ]


def append_safety_wal():
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
    from utils.sync.assignment import assign_in_transaction

    store = StrictFirestore()
    store.rows[('users', 'synthetic-account', 'conversations', 'live')] = row('live', lines(LIVE, 'socket:0'))
    incoming = row('upload', lines(SYNC, 'sync:wal'), sync_content_revision=1)
    incoming['_sync_lineage_eligible'] = True
    merged, created, kept = assign_in_transaction(
        store.transaction(),
        store.collection('users').document('synthetic-account'),
        incoming,
        target_id='live',
        decode=deepcopy,
        encode=deepcopy,
        invalidate=lambda _: None,
    )
    assert not created and merged['id'] == 'live' and merged['sync_live_target']
    return merged, kept


def projected(rows):
    from utils.conversations.v3 import outline, sync_repeats

    now = datetime.fromtimestamp(T, timezone.utc) + timedelta(hours=1)
    hidden = sync_repeats.HIDDEN
    return [line['text'] for group in outline.stretches(rows, now) for line in group['lines'] if not line.get(hidden)]


@pytest.mark.parametrize(
    'allowlist, fleet',
    [
        ('another-account', 'true'),  # production non-cohort user: fleet safety-WAL dedupe on
        ('another-account', 'false'),  # code default
        ('', 'false'),  # local stack: empty allowlist admits every uid, lineage dedupe on, no capture proof
        ('synthetic-account', 'true'),  # production cohort member without capture proof
    ],
)
def test_reworded_safety_wal_repeat_is_stored_and_hidden_by_the_projection(
    monkeypatch, cohort_from_env, allowlist, fleet
):
    monkeypatch.setenv('SYNC_LINEAGE_RESOLVE_UID_ALLOWLIST', allowlist)
    monkeypatch.setenv('SYNC_SAFETY_WAL_DEDUPE_ENABLED', fleet)
    monkeypatch.delenv('CONVERSATIONS_V3_SYNC_REPEAT_DEDUPE', raising=False)
    from config.sync_live_dedupe import sync_live_dedupe_active_for

    assert sync_live_dedupe_active_for('synthetic-account') == (allowlist in ('', 'synthetic-account'))
    merged, kept = append_safety_wal()
    stored = [segment['text'] for segment in merged['transcript_segments']]
    # Intake keeps every sync line, so the 33 s capture is stored twice (stored data stays as it is).
    assert len(kept) == len(SYNC)
    assert len(stored) == len(LIVE) + len(SYNC)
    assert LIVE[1][2] in stored and SYNC[2][2] in stored
    # The v3 conversation shows it once: the live lines and the words only the copy holds.
    assert projected([merged]) == [text for _, _, text in LIVE] + [ONLY_IN_COPY]


def test_kill_switch_off_shows_the_bound_copy_again(monkeypatch, cohort_from_env):
    monkeypatch.setenv('SYNC_LINEAGE_RESOLVE_UID_ALLOWLIST', 'another-account')
    monkeypatch.setenv('CONVERSATIONS_V3_SYNC_REPEAT_DEDUPE', 'off')
    merged, _ = append_safety_wal()
    assert len(projected([merged])) == len(LIVE) + len(SYNC)


def test_unbound_safety_copy_row_is_hidden_the_same_way(monkeypatch):
    """Whole-batch targeting found no live target: the copy is its own sync recording beside live."""
    monkeypatch.delenv('CONVERSATIONS_V3_SYNC_REPEAT_DEDUPE', raising=False)
    live = dict(row('live', lines(LIVE, 'socket:0')), status='completed')
    copy = dict(row('copy', lines(SYNC, 'sync:wal')), status='completed')
    assert projected([live, copy]) == [text for _, _, text in LIVE] + [ONLY_IN_COPY]
    monkeypatch.setenv('CONVERSATIONS_V3_SYNC_REPEAT_DEDUPE', 'off')
    assert len(projected([live, copy])) == len(LIVE) + len(SYNC)


def test_capture_proof_removes_only_a_cleanly_contained_repeat():
    """Best case for the cohort: every sync line capture-proven. Straddling and extending lines stay."""
    from utils.sync.live_speech_dedupe import drop_covered_repeats

    live = [dict(segment, timestamp=T + segment['start']) for segment in lines(LIVE, 'socket:0')]
    sync = [dict(segment, timestamp=T + segment['start']) for segment in lines(SYNC, 'sync:wal')]
    kept, report = drop_covered_repeats(
        sync, live, live_origin=T, live_pinned=False, verified_capture_indices=frozenset(range(len(sync)))
    )
    assert [segment['text'] for segment in kept] == [SYNC[0][2], SYNC[1][2], SYNC[3][2]]
    assert report['dropped_segments'] == 1


def test_fuller_sync_line_never_replaces_a_truncated_live_line():
    """Dedupe filters incoming sync lines only; a cut-off live line cannot cover the fuller sync line."""
    from utils.sync.live_speech_dedupe import drop_covered_repeats

    truncated = dict(lines(LIVE, 'socket:0')[2], end=28.9, text=LIVE[2][2].replace(' corner patch.', ''))
    truncated['timestamp'] = T + truncated['start']
    fuller = dict(lines(SYNC, 'sync:wal')[3], timestamp=T + SYNC[3][0])
    kept, report = drop_covered_repeats(
        [fuller], [truncated], live_origin=T, live_pinned=False, verified_capture_indices=frozenset({0})
    )
    assert kept == [fuller] and report['dropped_segments'] == 0


def test_projection_keeps_the_words_a_truncated_live_line_missed(monkeypatch):
    """The projection side of the same case: the cut-off live line's words hide, the rest of the copy stays."""
    monkeypatch.delenv('CONVERSATIONS_V3_SYNC_REPEAT_DEDUPE', raising=False)
    truncated = dict(lines(LIVE, 'socket:0')[2], end=28.9, text=LIVE[2][2].replace(' corner patch.', ''))
    live = row('live', [truncated])
    copy = row('copy', lines(SYNC[3:], 'sync:wal'))
    assert projected([live, copy]) == [truncated['text'], 'corner patch. Along the edge of the brick path']


def served(conversation, monkeypatch, path='/v1/conversations/garden'):
    """The lines an app that predates v3 reads for ``conversation``, on the detail route or the list."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from routers import conversations

    app = FastAPI()
    app.include_router(conversations.router)
    app.dependency_overrides[conversations.auth.get_current_user_uid] = lambda: 'synthetic-account'
    monkeypatch.setattr(conversations.media_disclosure.copies, 'evidence', lambda *a, **kw: {})
    monkeypatch.setattr(conversations, '_get_valid_conversation_by_id', lambda *_a, **_k: deepcopy(conversation))
    monkeypatch.setattr(conversations, '_heal_locked_conversations_if_eligible', lambda *_a, **_k: None)
    monkeypatch.setattr(conversations.transcribing_hold, 'read_admissions', lambda *_a, **_k: {})
    monkeypatch.setattr(
        conversations.conversations_db, 'get_conversations_without_photos', lambda *_a, **_k: [deepcopy(conversation)]
    )
    response = TestClient(app).get(path)
    assert response.status_code == 200, response.text
    body = response.json()
    return (body[0] if isinstance(body, list) else body)['transcript_segments']


def stored_for_wire(**extra):
    merged, _ = append_safety_wal()
    wire = dict(id='garden', status='completed', created_at=merged['started_at'], structured={'title': 'Garden'})
    wire['capture_evidence'] = None
    return {**merged, **wire, **extra}


@pytest.mark.parametrize('path', ['/v1/conversations/garden', '/v1/conversations'], ids=['detail', 'list'])
def test_an_app_that_predates_v3_reads_each_line_once(monkeypatch, path):
    monkeypatch.delenv('CONVERSATIONS_V3_SYNC_REPEAT_DEDUPE', raising=False)
    stored = stored_for_wire()
    before = deepcopy(stored)

    shown = served(stored, monkeypatch, path)

    assert [line['text'] for line in shown] == [text for _, _, text in LIVE] + [ONLY_IN_COPY]
    # Renames and edits name a line by id, so every shown line is a stored one at its stored time.
    by_id = {line['id']: line for line in stored['transcript_segments']}
    assert all(line['start'] == pytest.approx(by_id[line['id']]['start']) for line in shown)
    assert stored == before


def test_a_v3_conversation_and_the_kill_switch_serve_the_row_as_stored(monkeypatch):
    monkeypatch.delenv('CONVERSATIONS_V3_SYNC_REPEAT_DEDUPE', raising=False)
    assert len(served(stored_for_wire(v3_derived=True), monkeypatch)) == len(LIVE) + len(SYNC)
    monkeypatch.setenv('CONVERSATIONS_V3_SYNC_REPEAT_DEDUPE', 'off')
    assert len(served(stored_for_wire(), monkeypatch)) == len(LIVE) + len(SYNC)


@pytest.mark.parametrize(
    'scopes', [('socket:0', 'socket:0'), ('sync:a', 'sync:b'), ('legacy-conversation:x', 'sync:a')]
)
def test_a_row_without_a_live_line_beside_a_sync_line_is_returned_untouched(scopes):
    from utils.conversations.v3 import sync_repeats

    stored = row('r', lines(LIVE, scopes[0]) + lines(LIVE, scopes[1]))
    assert sync_repeats.as_served(stored) is stored


def test_search_title_star_and_the_shared_page_show_each_line_once(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from routers import conversations as router
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

    monkeypatch.delenv('CONVERSATIONS_V3_SYNC_REPEAT_DEDUPE', raising=False)
    stored = stored_for_wire(visibility='shared')
    before = deepcopy(stored)
    expected = [text for _, _, text in LIVE] + [ONLY_IN_COPY]
    app = FastAPI()
    app.include_router(router.router)
    for route in app.routes:
        for needed in getattr(getattr(route, 'dependant', None), 'dependencies', []):
            if needed.name == 'uid':
                app.dependency_overrides[needed.call] = lambda: 'synthetic-account'
    monkeypatch.setattr(router.media_disclosure, 'get_firestore_client', StrictFirestore)
    monkeypatch.setattr(router.media_disclosure.copies, 'evidence', lambda *a, **kw: {})
    monkeypatch.setattr(router, '_get_valid_conversation_by_id', lambda *_a, **_k: stored)
    monkeypatch.setattr(router, '_heal_locked_conversations_if_eligible', lambda *_a, **_k: None)
    monkeypatch.setattr(router.conversations_db, 'update_conversation_title', lambda *_a: None)
    monkeypatch.setattr(router.conversations_db, 'set_conversation_starred', lambda *_a: None)
    monkeypatch.setattr(
        router.conversations_db, 'get_conversations_by_id_without_photos', lambda *_a, **_k: [deepcopy(stored)]
    )
    monkeypatch.setattr(router.redis_db, 'get_conversation_uid', lambda _id: 'synthetic-account')
    monkeypatch.setattr(router, 'account_deletion_blocks_user_work', lambda _uid: False)
    monkeypatch.setattr(router.conversation_tombstones, 'is_deleted', lambda *_a: False)
    monkeypatch.setattr(router.media_disclosure, 'project_card', lambda _uid, _id, row: row)
    found = {'items': [{'id': 'garden'}], 'total_pages': 1, 'current_page': 1, 'per_page': 10}
    monkeypatch.setattr(router, 'search_conversations', lambda **_k: found)

    async def no_transcript_hits(*_a, **_k):
        return []

    monkeypatch.setattr(router, 'search_transcript_conversation_ids', no_transcript_hits)
    client = TestClient(app)

    def texts(row):
        return [line['text'] for line in row['transcript_segments']]

    path = '/v1/conversations/garden'
    assert texts(client.patch(f'{path}/title', params={'title': 'Beds'}).json()['conversation']) == expected
    assert texts(client.patch(f'{path}/starred', params={'starred': True}).json()['conversation']) == expected
    shared = client.get(f'{path}/shared')
    assert shared.status_code == 200, shared.text
    assert texts(shared.json()) == expected
    word = LIVE[0][2].split()[-1].strip('.,?!')
    [item] = client.post('/v1/conversations/search', json={'query': word}).json()['items']
    assert texts(item) == expected
    assert [quote['segment_id'] for quote in item['match_snippets']] == [stored['transcript_segments'][0]['id']]
    assert stored == before


def test_the_phone_transcript_by_line_id_shows_each_line_once_and_renames_read_the_stored_lines(monkeypatch):
    from utils import recording_speakers

    monkeypatch.delenv('CONVERSATIONS_V3_SYNC_REPEAT_DEDUPE', raising=False)
    stored = stored_for_wire()
    before = deepcopy(stored)
    monkeypatch.setattr(recording_speakers, 'read_product_conversation', lambda *_a: deepcopy(stored))
    monkeypatch.setattr(recording_speakers, 'scope_conversation_ids', lambda *_a: ['garden'])
    monkeypatch.setattr(recording_speakers, 'deleted_ids', lambda *_a: set())

    [shown] = recording_speakers.transcript('synthetic-account', 'garden')['conversations']

    lines = shown['transcript_segments']
    assert [line['text'] for line in lines] == [text for _, _, text in LIVE] + [ONLY_IN_COPY]
    assert {line['id'] for line in lines} <= {line['id'] for line in stored['transcript_segments']}
    # Renames pick their lines from members(), which still returns every stored one.
    [row], _ = recording_speakers.members('synthetic-account', 'garden')
    assert row['transcript_segments'] == before['transcript_segments']
