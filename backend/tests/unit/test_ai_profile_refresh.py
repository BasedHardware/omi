"""Backend-owned AI user profile: cadence, admission, source selection and the write."""

from __future__ import annotations

from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from importlib.util import module_from_spec, spec_from_file_location
from types import SimpleNamespace

import fakeredis
import pytest

from models.memories import Evidence, MemoryDB
from utils import ai_profile_refresh as refresh
from utils.llm.ai_user_profile import ProfileSynthesis

UID = 'uid-ai-profile-refresh'
NOW = datetime(2026, 11, 16, 12, 0, tzinfo=timezone.utc)
REAL_PROFILE_WRITE = refresh.users_db.write_ai_user_profile_if_unchanged
REAL_COLLECT_SOURCES = refresh.collect_sources
REAL_PROFILE_SYNTHESIZE = refresh.profile_llm.synthesize_ai_user_profile


class FakeStore:
    def __init__(self, profile=None):
        self.profile = profile
        self.writes: list[dict] = []

    def get(self, uid):
        return self.profile

    def write_if_unchanged(self, uid, expected_text, profile, **kwargs):
        if str((self.profile or {}).get('profile_text') or '').strip() != expected_text:
            return False
        self.writes.append(profile)
        self.profile = profile
        return True


class FakeLock:
    def __init__(self, acquired=True, raises=False, cooldown_free=True):
        self.acquired = acquired
        self.raises = raises
        self.cooldown_free = cooldown_free
        self.ttls: list[int] = []
        self.cooldown_ttls: list[int] = []
        self.released = 0

    def acquire(self, uid, ttl=600):
        if self.raises:
            raise ConnectionError('redis down')
        self.ttls.append(ttl)
        return self.acquired

    def cooldown(self, uid, ttl=3600, *, token=None):
        if self.raises:
            raise ConnectionError('redis down')
        self.cooldown_ttls.append(ttl)
        return self.cooldown_free

    def release(self, uid):
        self.released += 1


@pytest.fixture
def wired(monkeypatch):
    store = FakeStore()
    lock = FakeLock()
    calls: dict = {}

    def fake_synthesize(uid, sources, **kwargs):
        calls['sources'] = sources
        calls['kwargs'] = kwargs
        return ProfileSynthesis(profile_text='- User is an engineer', data_sources_used=['memories'], item_count=3)

    monkeypatch.setattr(refresh.users_db, 'get_ai_user_profile', store.get)
    monkeypatch.setattr(refresh.users_db, 'get_ai_user_profile_fresh', store.get)
    monkeypatch.setattr(refresh.users_db, 'write_ai_user_profile_if_unchanged', store.write_if_unchanged)
    monkeypatch.setattr(refresh.redis_db, 'try_acquire_ai_profile_refresh_lock', lock.acquire)
    monkeypatch.setattr(refresh.redis_db, 'release_ai_profile_refresh_lock', lock.release)
    monkeypatch.setattr(refresh.redis_db, 'try_acquire_ai_profile_auto_cooldown', lock.cooldown)
    monkeypatch.setattr(refresh, 'generated_compute_allowed', lambda uid, feature: True)
    monkeypatch.setattr(
        refresh,
        'collect_sources',
        lambda uid, now=None: (
            refresh.profile_llm.ProfileSources(memories=['[work] engineer'], goals=['ship', 'run']),
            (),
        ),
    )
    monkeypatch.setattr(refresh.profile_llm, 'synthesize_ai_user_profile', fake_synthesize)
    monkeypatch.delenv(refresh.KILL_SWITCH_ENV, raising=False)
    monkeypatch.delenv('AI_PROFILE_STRICT_MEMORY_GATE_ENABLED', raising=False)
    return store, lock, calls


def test_is_stale_uses_backend_refresh_stamp_only():
    assert refresh.is_stale(None, NOW)
    # A client-generated or user-edited profile has no backend stamp: due for a refresh.
    assert refresh.is_stale({'profile_text': 'x', 'generated_at': NOW.isoformat()}, NOW)
    assert not refresh.is_stale({'refreshed_at': (NOW - timedelta(hours=2)).isoformat()}, NOW)
    assert refresh.is_stale({'refreshed_at': (NOW - timedelta(hours=21)).isoformat()}, NOW)
    assert refresh.is_stale({'refreshed_at': 'not-a-time'}, NOW)


def test_stale_profile_is_regenerated_and_written(wired):
    store, lock, calls = wired
    store.profile = {'profile_text': '- old fact', 'source': 'client'}

    assert refresh.refresh_if_stale(UID) == 'written'

    written = store.writes[-1]
    assert written['profile_text'] == '- User is an engineer'
    assert written['source'] == 'backend'
    assert written['data_sources_used'] == 3
    assert written['refreshed_at'] == written['generated_at']
    assert calls['kwargs'] == {'past_profiles': [], 'latest_past_user_edited': False}
    # The hourly cooldown stays (no retry loop); the in-progress lock is released so an
    # explicit Generate Now is not blocked by a finished automatic run.
    assert lock.cooldown_ttls == [3600] and lock.ttls == [600] and lock.released == 1


def test_user_edit_is_merged_as_correction(wired):
    store, _, calls = wired
    store.profile = {'profile_text': '- User lives in Hanoi', 'source': 'user_edit'}

    assert refresh.refresh_if_stale(UID) == 'written'
    assert calls['kwargs']['latest_past_user_edited'] is True
    assert calls['kwargs']['past_profiles'] == ['- User lives in Hanoi']


def test_fresh_profile_skips_without_lock_or_spend(wired):
    store, lock, calls = wired
    store.profile = {'profile_text': 'x', 'refreshed_at': datetime.now(timezone.utc).isoformat()}

    assert refresh.refresh_if_stale(UID) == 'fresh'
    assert lock.ttls == [] and 'kwargs' not in calls and store.writes == []


@pytest.mark.parametrize(
    'setup, outcome',
    [
        (lambda m, lock: setattr(lock, 'cooldown_free', False), 'cooldown'),
        (lambda m, lock: setattr(lock, 'acquired', False), 'locked'),
        (lambda m, lock: setattr(lock, 'raises', True), 'lock_unavailable'),
        (lambda m, lock: m.setattr(refresh, 'generated_compute_allowed', lambda uid, feature: False), 'compute_denied'),
        (lambda m, lock: m.setenv(refresh.KILL_SWITCH_ENV, 'false'), 'disabled'),
    ],
)
def test_automatic_refresh_spends_nothing_when_not_admitted(wired, monkeypatch, setup, outcome):
    store, lock, calls = wired
    setup(monkeypatch, lock)

    assert refresh.refresh_if_stale(UID) == outcome
    assert store.writes == [] and 'kwargs' not in calls


def test_edit_during_synthesis_wins(wired, monkeypatch):
    store, _, _ = wired
    store.profile = {'profile_text': '- old', 'source': 'backend'}
    original = refresh.profile_llm.synthesize_ai_user_profile

    def edit_then_synthesize(uid, sources, **kwargs):
        store.profile = {'profile_text': '- user fixed this', 'source': 'user_edit'}
        return original(uid, sources, **kwargs)

    monkeypatch.setattr(refresh.profile_llm, 'synthesize_ai_user_profile', edit_then_synthesize)

    assert refresh.refresh_if_stale(UID) == 'superseded'
    assert store.writes == []
    assert store.profile['profile_text'] == '- user fixed this'


def test_failures_never_write_or_raise(wired, monkeypatch):
    store, _, _ = wired
    monkeypatch.setattr(refresh.profile_llm, 'synthesize_ai_user_profile', lambda *a, **k: None)
    assert refresh.refresh_if_stale(UID) == 'ai_profile_synthesis_failed'

    def insufficient_credits(*_args, **_kwargs):
        raise refresh.profile_llm.ProfileSynthesisInsufficientCredits('spent')

    monkeypatch.setattr(refresh.profile_llm, 'synthesize_ai_user_profile', insufficient_credits)
    assert refresh.refresh_if_stale(UID) == 'ai_profile_synthesis_insufficient_credits'
    assert store.writes == []

    monkeypatch.setattr(refresh, 'collect_sources', lambda uid, now=None: (refresh.profile_llm.ProfileSources(), ()))
    assert refresh.refresh_if_stale(UID) == 'ai_profile_insufficient_data'

    monkeypatch.setattr(refresh, 'collect_sources', lambda uid, now=None: 1 / 0)
    assert refresh.refresh_if_stale(UID) == 'error'
    assert store.writes == []


def test_stage2_credit_refusal_does_not_replace_a_user_edited_profile(wired, monkeypatch):
    store, _, _ = wired
    original_profile = {'profile_text': '- user-edited fact', 'source': 'user_edit'}
    store.profile = original_profile.copy()

    class GatewayQuotaError(Exception):
        status_code = 502

    class FakeLLM:
        def __init__(self):
            self.calls = 0

        def bind(self, **kwargs):
            return self

        def invoke(self, messages):
            self.calls += 1
            if self.calls == 1:
                return SimpleNamespace(content='- fresh source fact')
            raise GatewayQuotaError('provider request failed: provider_402_omi_paid')

    llm = FakeLLM()
    monkeypatch.setattr(refresh.profile_llm, 'synthesize_ai_user_profile', REAL_PROFILE_SYNTHESIZE)
    monkeypatch.setattr(refresh.profile_llm, 'get_llm', lambda feature, *, request_timeout: llm)
    monkeypatch.setattr(refresh.profile_llm, 'track_usage', lambda *args, **kwargs: nullcontext())

    outcome = refresh.refresh_if_stale(UID)
    assert llm.calls == 2
    assert outcome == 'ai_profile_synthesis_insufficient_credits'
    assert store.writes == []
    assert store.profile == original_profile


def test_refresh_now_ignores_cadence_and_cooldown_and_releases_lock(wired):
    store, lock, _ = wired
    lock.cooldown_free = False
    store.profile = {'profile_text': 'x', 'refreshed_at': datetime.now(timezone.utc).isoformat()}

    assert refresh.refresh_now(UID)['source'] == 'backend'
    assert lock.ttls == [600] and lock.released == 1 and lock.cooldown_ttls == []


def test_refresh_now_fails_closed_without_redis(wired):
    store, lock, calls = wired
    lock.raises = True
    with pytest.raises(refresh.RefreshError) as exc:
        refresh.refresh_now(UID)
    assert exc.value.code == 'ai_profile_refresh_unavailable'
    assert 'kwargs' not in calls and store.writes == []


def test_failed_automatic_refresh_releases_in_progress_lock(wired, monkeypatch):
    _, lock, _ = wired
    monkeypatch.setattr(refresh.profile_llm, 'synthesize_ai_user_profile', lambda *a, **k: None)
    assert refresh.refresh_if_stale(UID) == 'ai_profile_synthesis_failed'
    assert lock.released == 1


def test_schedule_refresh_is_bounded_per_process(monkeypatch):
    monkeypatch.delenv(refresh.KILL_SWITCH_ENV, raising=False)
    monkeypatch.delenv('AI_PROFILE_STRICT_MEMORY_GATE_ENABLED', raising=False)
    queued: list = []
    monkeypatch.setattr(refresh, 'submit_with_context', lambda executor, fn, *args: queued.append((fn, args)))
    monkeypatch.setattr(refresh, '_automatic_slots', refresh.threading.BoundedSemaphore(2))

    stale = {'profile_text': 'x'}
    assert refresh.schedule_refresh('a', stale, known=True)
    assert refresh.schedule_refresh('b', None, known=True)
    assert not refresh.schedule_refresh('c', stale, known=True)  # both slots busy
    fresh = {'refreshed_at': datetime.now(timezone.utc).isoformat()}
    assert not refresh.schedule_refresh('d', fresh, known=True)
    assert [args[0] for _, args in queued] == ['a', 'b']

    # A finished run frees its slot.
    monkeypatch.setattr(refresh, 'refresh_if_stale', lambda uid, **kwargs: 'written')
    queued[0][0](*queued[0][1])
    assert refresh.schedule_refresh('c', stale, known=True)

    monkeypatch.setenv(refresh.KILL_SWITCH_ENV, 'off')
    assert not refresh.schedule_refresh('e', stale, known=True)


def test_schedule_refresh_releases_slot_when_submit_fails(monkeypatch):
    monkeypatch.delenv(refresh.KILL_SWITCH_ENV, raising=False)
    monkeypatch.delenv('AI_PROFILE_STRICT_MEMORY_GATE_ENABLED', raising=False)
    slots = refresh.threading.BoundedSemaphore(1)
    monkeypatch.setattr(refresh, '_automatic_slots', slots)

    def saturated(*args):
        raise RuntimeError('executor saturated')

    monkeypatch.setattr(refresh, 'submit_with_context', saturated)
    assert not refresh.schedule_refresh('a', None, known=True)
    assert slots.acquire(blocking=False)


def test_refresh_now_reports_in_progress(wired):
    _, lock, _ = wired
    lock.acquired = False
    with pytest.raises(refresh.RefreshError) as exc:
        refresh.refresh_now(UID)
    assert exc.value.code == 'ai_profile_refresh_in_progress'


def _memory(key, **fields):
    return MemoryDB(id=key, uid=UID, content=f'fact {key}', created_at=NOW, updated_at=NOW, **fields)


def test_profile_rebuild_rejects_weak_inputs_and_drops_generated_history(wired, monkeypatch):
    store, _, _ = wired
    store.profile = {'profile_text': '- stale poisoned bullet', 'source': 'backend'}
    first = Evidence(evidence_id='one', independence_group='capture')
    same = Evidence(evidence_id='two', independence_group='capture')
    second = Evidence(evidence_id='three', independence_group='other')
    old = Evidence(evidence_id='old', independence_group='old', captured_at=NOW - timedelta(days=8))
    weak = dict(memory_tier='short_term', subject_attribution='unknown', veracity=0.45, evidence=[first])
    rows = [
        _memory('mem_ed331554', subject_attribution='third_party', veracity=0.37, evidence=[first]),
        _memory('mem_c79b5148', **weak),
        _memory('mem_30bbd990', **weak),
        _memory('repeat', memory_tier='short_term', evidence=[first, same]),
        _memory(
            'removed',
            memory_tier='short_term',
            evidence=[first, second.model_copy(update={'redaction_status': 'tombstoned'})],
        ),
        _memory('inference', ledger_schema_version='knowledge_ledger.v1', memory_tier='long_term'),
        _memory('historical', memory_tier='short_term', evidence=[old], veracity=0.8),
        _memory('rejected', user_review=False, manually_added=True),
        _memory('corroborated', memory_tier='short_term', evidence=[first, second]),
        _memory('confident', memory_tier='short_term', veracity=0.5, evidence=[first]),
        _memory('durable', memory_tier='long_term', evidence=[old]),
        _memory('manual', manually_added=True, evidence=[old]),
        _memory('confirmed', user_review=True, **weak),
        _memory('owner', memory_tier='short_term', subject_attribution='user', evidence=[first]),
        _memory('legacy'),
        _memory('untagged', memory_tier='short_term'),
    ]
    monkeypatch.setattr(refresh, 'get_firestore_client', lambda: None)
    monkeypatch.setattr(refresh, 'MemoryService', lambda db_client: SimpleNamespace(read=lambda uid, limit: rows))
    monkeypatch.setattr(refresh, 'collect_sources', REAL_COLLECT_SOURCES)
    monkeypatch.setattr(refresh, '_conversations', lambda uid, now: ([], ()))
    for getter in ('_tasks', '_goals', '_messages'):
        monkeypatch.setattr(refresh, getter, lambda uid: [])
    prompts = []

    def invoke(uid, system, prompt):
        prompts.append(prompt)
        return '- fresh'

    monkeypatch.setattr(refresh.profile_llm, 'synthesize_ai_user_profile', REAL_PROFILE_SYNTHESIZE)
    monkeypatch.setattr(refresh.profile_llm, '_invoke', invoke)
    profile = refresh.refresh_now(UID)
    expected = ['corroborated', 'confident', 'durable', 'manual', 'confirmed', 'owner', 'legacy', 'untagged']
    assert profile['source_memory_ids'] == expected
    assert len(prompts) == 1
    assert 'stale poisoned bullet' not in prompts[0]
    assert prompts[0].splitlines()[-len(expected) :] == [f'[interesting] fact {key}' for key in expected]
    assert all(row.content not in prompts[0] for row in rows if row.id not in expected)

    store.profile = {'profile_text': '- prior', 'source': 'backend'}
    monkeypatch.setenv('AI_PROFILE_STRICT_MEMORY_GATE_ENABLED', 'false')
    profile = refresh.refresh_now(UID)
    assert 'mem_ed331554' in profile['source_memory_ids']
    assert 'rejected' not in profile['source_memory_ids']
    assert len(prompts) == 3 and '- prior' in prompts[-1]


@pytest.mark.parametrize('status', ['redacted', 'purged', 'tombstoned'])
def test_withdrawn_evidence_cannot_corroborate_or_preserve_stale_confidence(status):
    active = Evidence(evidence_id='one', independence_group='capture')
    removed = Evidence(evidence_id='two', independence_group='other', redaction_status=status)
    for score in (None, 0.67):
        row = _memory('withdrawn', memory_tier='short_term', evidence=[active, removed], veracity=score)
        assert not refresh._profile_memory_eligible(row)


def test_profile_text_edit_clears_stale_memory_ids(monkeypatch):
    from unittest.mock import Mock

    profile = {'profile_text': '- previous', 'source_memory_ids': ['old']}
    monkeypatch.setattr(refresh.users_db, '_get_ai_user_profile_from_firestore', lambda uid: profile)
    db = Mock()

    def apply_update(updates):
        for path, value in updates.items():
            key = path.removeprefix('ai_user_profile.')
            if value is refresh.users_db.firestore.DELETE_FIELD:
                profile.pop(key, None)
            else:
                profile[key] = value

    db.collection.return_value.document.return_value.update.side_effect = apply_update
    monkeypatch.setattr(refresh.users_db, 'db', db)
    monkeypatch.setattr(refresh.users_db, 'invalidate', Mock())
    assert refresh.users_db.update_ai_user_profile(UID, data_sources_used=3)['source_memory_ids'] == ['old']
    edited = refresh.users_db.update_ai_user_profile(UID, profile_text='- corrected', source='user_edit')
    assert 'source_memory_ids' not in edited


def test_profile_input_ids_stop_at_prompt_budget(wired, monkeypatch):
    keys = [f'mem_{i}' for i in range(100)]
    sources = refresh.profile_llm.ProfileSources(
        memories=[f'line {i} ' + 'x' * 950 for i in range(100)], source_memory_ids=keys
    )
    monkeypatch.setattr(refresh, 'collect_sources', lambda uid, now: (sources, ()))
    monkeypatch.setattr(refresh.profile_llm, 'synthesize_ai_user_profile', REAL_PROFILE_SYNTHESIZE)
    prompts = []

    def invoke(uid, system, prompt):
        prompts.append(prompt)
        return '- fresh'

    monkeypatch.setattr(refresh.profile_llm, '_invoke', invoke)
    profile = refresh.refresh_now(UID)
    count = sum(line.startswith('line ') for line in prompts[0].splitlines())
    assert 0 < count < len(keys)
    assert profile['source_memory_ids'] == keys[:count]
    assert 'mem_' not in prompts[0]


def test_collect_sources_formats_lines_and_survives_a_failed_source(monkeypatch):
    from types import SimpleNamespace

    class FakeMemories:
        def __init__(self, db_client=None):
            pass

        def read(self, uid, limit):
            assert limit == 100
            return [
                SimpleNamespace(id='mock', category=SimpleNamespace(value='interesting'), content='likes tea'),
                SimpleNamespace(id='mock', category='system', content='works on Omi'),
                SimpleNamespace(id='mock', category='system', content='hidden'),
                SimpleNamespace(id='mock', category='system', content=''),
            ]

    monkeypatch.setattr(refresh, 'MemoryService', FakeMemories)
    monkeypatch.setattr(refresh, 'get_firestore_client', lambda: object())
    monkeypatch.setattr(refresh, '_profile_memory_eligible', lambda memory: memory.content != 'hidden')
    monkeypatch.setattr(
        refresh.action_items_db,
        'get_action_items',
        lambda uid, limit: [
            {'description': 'ship profile', 'completed': False, 'priority': 'high'},
            {'description': 'old', 'completed': True},
            {'description': ''},
        ],
    )
    monkeypatch.setattr(
        refresh.goals_db,
        'get_all_goals',
        lambda uid: [{'title': 'Run 100km', 'current_value': 25, 'target_value': 100}, {'title': 'Read'}],
    )

    def conversations(uid, **kwargs):
        assert kwargs['start_date'] == NOW - timedelta(days=7)
        assert kwargs['end_date'] == NOW
        assert kwargs['limit'] == 20
        return [
            {
                'id': 'backfill',
                'arrival_at': NOW,
                'finished_at': (NOW - timedelta(days=7, seconds=1)).isoformat(),
                'updated_at': NOW,
                'structured': {'title': 'Old import'},
            },
            {
                'id': 'standup',
                'arrival_at': NOW,
                'finished_at': NOW - timedelta(days=7),
                'updated_at': NOW,
                'sync_content_revision': 2,
                'transcript_segments': [],
                'structured': {'title': 'Standup', 'overview': 'Planned the week'},
            },
            {'structured': {}},
        ]

    monkeypatch.setattr(refresh.conversations_db, 'get_conversations_without_photos', conversations)
    monkeypatch.setattr(refresh.conversation_tombstones_db, 'is_deleted', lambda uid, cid: False)
    monkeypatch.setattr(refresh.chat_db, 'get_messages', lambda uid, limit, *, for_model: 1 / 0)

    sources, inputs = refresh.collect_sources(UID, NOW)
    assert inputs == (refresh.ProfileConversationInput('standup', 2, NOW),)

    assert sources.memories == ['[interesting] likes tea', '[system] works on Omi']
    assert sources.tasks == ['[todo/high] ship profile', '[done/medium] old']
    assert sources.goals == ['Run 100km (25% complete)', 'Read (0% complete)']
    assert sources.conversations == ['Standup: Planned the week']
    assert sources.messages == []


@pytest.mark.parametrize(
    'stored, expected, written',
    [
        ({'profile_text': '- old'}, '- old', True),
        ({'profile_text': '- user fixed this', 'source': 'user_edit'}, '- old', False),
        (None, '', False),
    ],
)
def test_compare_and_write_is_transactional(stored, expected, written):
    import database.users as users_db
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

    rows = {} if stored is None else {('users', UID): {'name': 'x', 'ai_user_profile': stored}}
    client = StrictFirestore(rows)
    profile = {'profile_text': '- new', 'source': 'backend'}

    assert users_db.write_ai_user_profile_if_unchanged(UID, expected, profile, firestore_client=client) is written
    after = client.rows.get(('users', UID))
    if written:
        assert after['ai_user_profile'] == profile and after['name'] == 'x'
    else:
        assert after == (None if stored is None else {'name': 'x', 'ai_user_profile': stored})


@pytest.mark.parametrize(
    ('race', 'expected'),
    [
        ('trigger_revision', 'source_fenced'),
        ('trigger_tombstone', 'source_fenced'),
        ('trigger_owner', 'source_fenced'),
        ('input_revision', 'source_fenced'),
        ('input_notes', 'source_fenced'),
        ('input_tombstone', 'source_fenced'),
        ('account', 'account_fenced'),
        ('none', 'written'),
    ],
)
def test_scheduled_profile_revalidates_trigger_and_actual_inputs(wired, monkeypatch, race, expected):
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreDocument

    trigger = ('users', UID, 'conversations', 'trigger')
    sampled = ('users', UID, 'conversations', 'sampled')
    user = ('users', UID)
    client = StrictFirestore(
        {
            user: {'ai_user_profile': {}},
            trigger: {'sync_content_revision': 3},
            sampled: {
                'sync_content_revision': 2,
                'transcript_segments': [],
                'structured': {'title': 'Fixture'},
                'updated_at': NOW,
            },
        }
    )
    original_get = StrictFirestoreDocument.get

    def get_with_update_time(ref, *args, **kwargs):
        snapshot = original_get(ref, *args, **kwargs)
        snapshot.update_time = client.rows.get(ref.path, {}).get('updated_at')
        return snapshot

    def synthesize(*args, **kwargs):
        if race == 'trigger_revision':
            client.rows[trigger]['sync_content_revision'] += 1
        elif race == 'trigger_tombstone':
            client.rows[('users', UID, 'deleted_conversations', 'trigger')] = {}
        elif race == 'trigger_owner':
            client.rows[trigger].update(finalization_engine='go', finalization_owner_epoch=1)
        elif race == 'input_revision':
            client.rows[sampled]['sync_content_revision'] += 1
        elif race == 'input_notes':
            client.rows[sampled]['updated_at'] = NOW + timedelta(seconds=1)
        elif race == 'input_tombstone':
            client.rows[('users', UID, 'deleted_conversations', 'sampled')] = {}
        elif race == 'account':
            client.rows[('account_deletions', UID)] = {'wipe_status': 'pending_deletion'}
        return ProfileSynthesis(profile_text='Fixture profile', data_sources_used=['conversations'], item_count=1)

    monkeypatch.setattr(StrictFirestoreDocument, 'get', get_with_update_time)
    monkeypatch.setattr(refresh.users_db, 'get_data_plane_firestore_client', lambda: client)
    # The cadence fixture stubs persistence. Use the real transactional writer here.
    monkeypatch.setattr(refresh.users_db, 'write_ai_user_profile_if_unchanged', REAL_PROFILE_WRITE)
    monkeypatch.setattr(refresh.redis_db, 'try_acquire_ai_profile_auto_cooldown', lambda *a, **k: True)
    monkeypatch.setattr(refresh.redis_db, 'settle_ai_profile_auto_cooldown', lambda *a, **k: False)
    monkeypatch.setattr(
        refresh.conversations_db,
        'get_conversations_without_photos',
        lambda *a, **k: [{'id': 'sampled', **client.rows[sampled]}],
    )
    monkeypatch.setattr(
        refresh.conversation_tombstones_db,
        'is_deleted',
        lambda uid, cid: ('users', uid, 'deleted_conversations', cid) in client.rows,
    )
    monkeypatch.setattr(refresh, 'collect_sources', REAL_COLLECT_SOURCES)
    for getter in ('_memories', '_tasks', '_goals', '_messages'):
        monkeypatch.setattr(refresh, getter, lambda uid: [])
    monkeypatch.setattr(refresh.profile_llm, 'synthesize_ai_user_profile', synthesize)

    effect_source = refresh.ConversationEffectSource('trigger', 3, None)
    assert refresh.refresh_if_stale(UID, effect_source=effect_source) == expected
    assert bool(client.transactions[-1].updates) is (expected == 'written')
    assert bool(client.rows[user]['ai_user_profile']) is (expected == 'written')


@pytest.mark.parametrize(
    'changed',
    [
        {},
        {'finalization_engine': 'python'},
        {'finalization_owner_epoch': 3},
        {'finalization_job_id': 'replacement-job'},
        {'finalization_revision': 4},
        {'sync_content_revision': 5},
    ],
)
def test_go_finalization_profile_refresh_checks_source_at_commit(wired, monkeypatch, changed):
    from database.conversation_effect_fence import GoConversationEffectSource
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

    _, lock, _ = wired
    user = ('users', UID)
    source = (*user, 'conversations', 'trigger')
    client = StrictFirestore(
        {
            user: {'ai_user_profile': {}},
            source: {
                'finalization_engine': 'go',
                'finalization_owner_epoch': 2,
                'finalization_job_id': 'claimed-job',
                'finalization_revision': 3,
                'sync_content_revision': 4,
            },
        }
    )

    def synthesize(*args, **kwargs):
        client.rows[source].update(changed)
        return ProfileSynthesis(profile_text='Fixture profile', data_sources_used=['memories'], item_count=1)

    monkeypatch.setattr(refresh.users_db, 'get_data_plane_firestore_client', lambda: client)
    monkeypatch.setattr(refresh.users_db, 'write_ai_user_profile_if_unchanged', REAL_PROFILE_WRITE)
    monkeypatch.setattr(refresh.redis_db, 'settle_ai_profile_auto_cooldown', lambda *a, **k: False)
    monkeypatch.setattr(refresh.profile_llm, 'synthesize_ai_user_profile', synthesize)

    effect_source = GoConversationEffectSource('trigger', 4, 2, 'claimed-job', 3)
    outcome = refresh.refresh_for_finalization(UID, effect_source=effect_source)
    assert outcome == ('source_fenced' if changed else 'written')
    assert bool(client.rows[user]['ai_user_profile']) is not bool(changed)
    assert lock.released == 1


# Save the Redis adapters before the cadence fixture replaces them.
REAL_ADMIT = refresh.redis_db.try_acquire_ai_profile_auto_cooldown
REAL_SETTLE = refresh.redis_db.settle_ai_profile_auto_cooldown
REAL_LOCK = refresh.redis_db.try_acquire_ai_profile_refresh_lock
REAL_UNLOCK = refresh.redis_db.release_ai_profile_refresh_lock


@pytest.mark.parametrize(
    ('source_fenced', 'independent_fences', 'expected'),
    [
        (False, 0, 'written'),
        (True, 0, 'written'),
        (True, 1, 'written'),
        (True, 3, 'source_fence_retry_exhausted'),
    ],
    ids=['conversation_writes', 'independent_writes', 'independent_refetches', 'independent_exhausts'],
)
def test_independent_refresh_survives_a_cross_instance_cooldown(
    wired, monkeypatch, source_fenced, independent_fences, expected
):
    store, _, _ = wired
    spec = spec_from_file_location('profile_refresh_other_instance', refresh.__file__)
    assert spec is not None and spec.loader is not None
    other = module_from_spec(spec)
    spec.loader.exec_module(other)
    assert other._automatic_slots is not refresh._automatic_slots

    server = fakeredis.FakeServer()
    first = fakeredis.FakeRedis(server=server)
    second = fakeredis.FakeRedis(server=server)
    monkeypatch.setattr(refresh.redis_db, 'r', first)
    monkeypatch.setattr(refresh.redis_db, 'try_acquire_ai_profile_auto_cooldown', REAL_ADMIT)
    monkeypatch.setattr(refresh.redis_db, 'settle_ai_profile_auto_cooldown', REAL_SETTLE)
    monkeypatch.setattr(refresh.redis_db, 'try_acquire_ai_profile_refresh_lock', REAL_LOCK)
    monkeypatch.setattr(refresh.redis_db, 'release_ai_profile_refresh_lock', REAL_UNLOCK)
    queued = []
    monkeypatch.setattr(other, 'submit_with_context', lambda executor, fn, *args: queued.append((fn, args)))

    attempts = []
    collected = []
    collect_sources = refresh.collect_sources
    cooldown_key = f'users:{UID}:ai_profile_auto_cooldown'
    source = refresh.ConversationEffectSource('trigger', 3, None)
    exhausted = refresh.SOURCE_FENCE_RETRY_EXHAUSTED
    count_before = exhausted.collect()[0].samples[0].value

    def collect(uid, now):
        sources, _ = collect_sources(uid, now)
        sampled = refresh.ProfileConversationInput('sampled', len(collected), NOW)
        collected.append(sampled)
        return sources, (sampled,)

    def write(uid, expected_text, profile, *, effect_source, conversation_inputs):
        attempts.append(effect_source)
        assert conversation_inputs == (collected[len(attempts) - 1],)
        if effect_source is not None:
            # Finish the other instance's queued job before the first reaches
            # its Firestore refusal. No process-local state crosses this seam.
            assert other.schedule_refresh(uid, None, known=True)
            fn, args = queued.pop()
            with monkeypatch.context() as pod:
                pod.setattr(refresh.redis_db, 'r', second)
                fn(*args)
            assert first.get(cooldown_key).endswith(b':pending')
            assert store.writes == []
            if source_fenced:
                raise refresh.ConversationEffectSourceChanged('fixture trigger changed while generating')
        else:
            # The reservation survives a fenced retry and excludes new work
            # while the next attempt reads fresh inputs.
            assert first.get(cooldown_key).endswith(b':independent')
            assert not REAL_ADMIT(uid, token='abcdef')
            if len(attempts) - 1 <= independent_fences:
                raise refresh.ConversationEffectSourceChanged('fixture sampled input changed while generating')
        return store.write_if_unchanged(uid, expected_text, profile)

    monkeypatch.setattr(refresh, 'collect_sources', collect)
    monkeypatch.setattr(refresh.users_db, 'write_ai_user_profile_if_unchanged', write)
    assert refresh.refresh_if_stale(UID, effect_source=source) == expected
    assert queued == []
    exhausted_retry = expected == 'source_fence_retry_exhausted'
    independent_attempts = independent_fences + (source_fenced and not exhausted_retry)
    assert attempts == [source] + [None] * independent_attempts
    assert len(collected) == len(attempts)
    assert first.get(cooldown_key) == (None if source_fenced else b'1')
    assert len(store.writes) == (0 if exhausted_retry else 1)
    count = exhausted.collect()[0].samples[0]
    assert count.value - count_before == int(exhausted_retry)
    assert count.labels == {}


def test_stale_profile_cooldown_token_cannot_consume_new_owner_demand(monkeypatch):
    client = fakeredis.FakeRedis()
    monkeypatch.setattr(refresh.redis_db, 'r', client)
    key = f'users:{UID}:ai_profile_auto_cooldown'
    assert REAL_ADMIT(UID, token='aaaa')
    assert REAL_SETTLE(UID, 'aaaa', source_fenced=True) is False
    assert REAL_ADMIT(UID, token='bbbb')
    assert not REAL_ADMIT(UID)
    assert REAL_SETTLE(UID, 'aaaa', source_fenced=True) is False
    assert client.get(key) == b'conversation:bbbb:pending'
    assert REAL_SETTLE(UID, 'bbbb', source_fenced=True) is True
    assert client.get(key) == b'conversation:bbbb:independent'
    refresh.redis_db.finish_ai_profile_auto_retry(UID, 'aaaa', clear=True)
    assert client.get(key) == b'conversation:bbbb:independent'
    refresh.redis_db.finish_ai_profile_auto_retry(UID, 'bbbb', clear=True)
    assert client.get(key) is None


def test_profile_history_requests_model_visibility(monkeypatch):
    from unittest.mock import Mock

    history = Mock(return_value=[])
    monkeypatch.setattr(refresh.chat_db, 'get_messages', history)
    refresh._messages(UID)
    history.assert_called_once_with(UID, limit=refresh.MESSAGE_LIMIT, for_model=True)


def test_stage2_prompt_drops_past_facts_the_new_profile_does_not_support(monkeypatch):
    prompts: list[str] = []

    def fake_invoke(uid, system_prompt, user_prompt):
        prompts.append(system_prompt)
        return '- Lives in Seattle'

    monkeypatch.setattr(refresh.profile_llm, '_invoke', fake_invoke)
    REAL_PROFILE_SYNTHESIZE(
        UID,
        refresh.profile_llm.ProfileSources(memories=['Lives in Seattle']),
        past_profiles=['- Works at SecretCo'],
        latest_past_user_edited=True,
    )

    stage2 = prompts[-1]
    assert len(prompts) == 2
    assert 'only if the NEW profile still supports it' in stage2
    assert 'drop its lines the NEW profile does not support' in stage2
    assert 'keep its statements' not in stage2
