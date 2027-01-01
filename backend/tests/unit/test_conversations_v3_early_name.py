"""Synthetic speech through the quiet task and the live read model."""

import re
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import fakeredis
import pytest
import yaml
from starlette.routing import Match

from database import conversations_v3 as store, conversations_v3_live as live
from database import early_name_budget
from database.account_deletion_marker import ACCOUNT_DELETION_COLLECTION
from routers import conversations_v3_tasks as tasks
from tests.unit.test_conversations_v3_claim_growth import strict, owners_import, path, UID  # noqa: F401
from utils import encryption
from utils.conversations.v3 import metrics, models, policy, service, triggers

BACKEND = Path(__file__).resolve().parents[2]
CID = 'synthetic-card'
NAME = ('Planning the release', 'Ship in October.')


def make_card(words=20):
    row = {
        'id': CID,
        'status': 'in_progress',
        'tile_state': 'live',
        'started_at': datetime.now(timezone.utc) - timedelta(minutes=4),
        'finished_at': datetime.now(timezone.utc) - timedelta(seconds=75),
        'v3_derived': True,
        'sync_content_revision': 1,
        'data_protection_level': 'standard',
        'structured': {'emoji': '💬', 'overview': ''},
        'transcript_segments': [{'text': 'topic ' * words, 'start': 0, 'end': 10}],
    }
    policy.plan_name(row)
    return row


@pytest.fixture(autouse=True)
def redis(monkeypatch):
    client = fakeredis.FakeRedis()
    monkeypatch.setattr(early_name_budget, '_client', client)
    return client


def spent(client):
    return sum(float(client.get(key)) for key in client.keys(early_name_budget.DAY_PREFIX + '*'))


def request(row):
    revision, due = row[policy.EARLY_NAME]['wake']
    return tasks.EarlyNameRequest(uid=UID, cid=CID, revision=revision, due=due)


@pytest.fixture
def answer(monkeypatch):
    return partial(monkeypatch.setattr, models, 'early_name')


@pytest.fixture
def card(strict, answer, monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_LIVE_TITLE', 'on')
    monkeypatch.setattr(store, 'encrypt', encryption.encrypt)
    strict.rows[path(CID)] = make_card()
    calls = []

    async def blocking(pool, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    monkeypatch.setattr(tasks, 'run_blocking', blocking)
    answer(lambda uid, text: calls.append(text) or NAME)
    return request(strict.rows[path(CID)]), calls


EXCLUDED = [
    {'deleted': True},
    {'is_deleted': True},
    {'v3_owner_deleted': True},
    {'discarded': True},
    {'is_locked': True},
    {'title_locked': True},
    {'sync_merged_into': 'other'},
    {'v3_audio_erased': True},
    {'v3_recording_text_erased': True},
    {'v3_silent_recovery': True},
    {'imported': True},
    {'processing_tier': 'historical'},
    {'data_protection_level': 'private'},
    {'data_protection_level': 'e2ee'},
    {'backfilled': True},
    {'home_hidden': True},
    {'hidden': True},
    {'pre_pairing_quarantined': True},
    {'home_content_invalidated': True},
    {'status': 'completed'},
    {'tile_state': 'writing'},
    {'recording': True},
    {'manual_end': True},
    {'user_title': 'Typed', 'structured': {'title': 'Typed'}},
    {'sync_content_revision': None},
]


@pytest.mark.asyncio
@pytest.mark.parametrize('change', EXCLUDED)
@pytest.mark.parametrize('during', [False, True])
async def test_transaction_fences(strict, card, change, during, answer):
    task, calls = card

    def change_card(uid, text):
        calls.append(text)
        strict.rows[path(CID)].update(change)
        return NAME

    if during:
        answer(change_card)
    else:
        strict.rows[path(CID)].update(change)
    await tasks.early_name(task, 0)
    assert len(calls) == int(during)
    row = strict.rows[path(CID)]
    assert row['structured'].get('title') == change.get('user_title')
    assert 'ciphertext' not in row[policy.EARLY_NAME]


@pytest.mark.parametrize('wipe', ['pending', 'cancelled', 'billing_failed'])
@pytest.mark.parametrize('during', [False, True])
def test_account_deletion(strict, card, wipe, during):
    row = strict.rows[path(CID)]
    args = (UID, CID, row[policy.EARLY_NAME]['wake'])
    options = {}
    if during:
        options = {'attempt': store.update_early_name(*args)['attempt'], 'result': NAME}
    strict.rows[(ACCOUNT_DELETION_COLLECTION, UID)] = {'wipe_status': wipe}
    assert bool(store.update_early_name(*args, **options)) == (wipe != 'pending')


@pytest.mark.asyncio
async def test_retry_is_one_call_and_only_patches_card(strict, card, caplog):
    task, calls = card
    before = deepcopy(strict.rows[path(CID)])
    await tasks.early_name(task, 0)
    await tasks.early_name(task, 0)
    row = strict.rows[path(CID)]
    assert len(calls) == 1
    assert set(strict.rows) == {path(CID)}
    changed = {key for key in row if before.get(key) != row[key]}
    assert changed <= {
        'structured',
        'home_display',
        'home_display_version',
        'home_sort_at',
        'home_started_at',
        'home_projection_schema',
        'home_has_tasks',
        policy.EARLY_NAME,
        policy.LIVE_TITLE_STATE,
    }
    assert row['structured'] == {**before['structured'], 'title': NAME[0]}
    assert row['status'] == 'in_progress' and metrics.FIRST_TITLE_FIELD not in row
    assert row[policy.EARLY_NAME]['first_at']
    assert NAME[1] not in str(row) and live.early_overview(UID, row) == NAME[1]
    assert not live.early_overview('other-owner', row)
    assert all(value not in caplog.text for value in (CID, 'topic', *NAME, 'other-owner'))


@pytest.mark.asyncio
async def test_new_words_during_call_and_overlapping_delivery(strict, card, answer):
    task, calls = card

    def move(uid, text):
        calls.append(text)
        row = strict.rows[path(CID)]
        assert not store.update_early_name(UID, CID, [1, task.due])
        row['sync_content_revision'] = 2
        row['transcript_segments'][0]['text'] += 'more ' * 22
        policy.plan_name(row)
        return NAME

    answer(move)
    await tasks.early_name(task, 0)
    assert len(calls) == 1
    row = strict.rows[path(CID)]
    assert not row['structured'].get('title') and request(row).revision == 2


@pytest.mark.asyncio
async def test_go_or_python_pending_source_blocks_publication(strict, card, answer):
    task, _ = card
    strict.rows[path(CID)]['v3_recording_ids'] = ['source']
    start = strict.rows[path(CID)]['started_at']
    end = strict.rows[path(CID)]['finished_at']
    source = {
        'id': 'source',
        'recording': True,
        'v3_pending': True,
        'sync_content_revision': 1,
        'started_at': start,
        'finished_at': end,
        'claims': [dict(conversation_id=CID, start=start, end=end)],
    }
    strict.rows[path('source')] = source
    policy.plan_name(strict.rows[path(CID)], {'source': source})
    calls = []
    source['sync_content_revision'] = 2
    assert await tasks.early_name(task, 0) == {} == await tasks.early_name(task, 0)
    assert not card[1]
    source['sync_content_revision'] = 1
    row = strict.rows[path(CID)]
    policy.plan_name(row, {'source': source})
    # The same revision and quiet minute still get a task name the queue has not seen.
    assert row[policy.EARLY_NAME]['wake'] == [task.revision, task.due + 1]
    task = request(row)

    def landed(uid, text):
        calls.append(text)
        strict.rows[path('source')]['sync_content_revision'] += 1
        return NAME

    answer(landed)
    await tasks.early_name(task, 0)
    assert len(calls) == 1
    assert not strict.rows[path(CID)]['structured'].get('title')


@pytest.mark.asyncio
async def test_a_card_finished_during_the_call_is_untouched(strict, card, answer):
    task, _ = card
    finished = {}

    def finish(uid, text):
        row = strict.rows[path(CID)]
        row.update(status='completed', tile_state='done', home_display={'title': 'The final title'})
        row['structured'] = {'title': 'The final title', 'overview': 'The final notes', 'emoji': '🎉'}
        finished.update(deepcopy(row))
        return NAME

    answer(finish)
    revision = strict.rows[path(CID)]['sync_content_revision']
    await tasks.early_name(task, 0)
    assert strict.rows[path(CID)] == finished and finished['sync_content_revision'] == revision


@pytest.mark.asyncio
async def test_a_crash_after_the_claim_never_pays_twice(strict, card):
    task, calls = card
    assert 'attempt' in store.update_early_name(UID, CID, [task.revision, task.due])
    await tasks.early_name(task, 1)
    policy.plan_name(strict.rows[path(CID)])
    assert not calls and 'wake' not in strict.rows[path(CID)][policy.EARLY_NAME]


@pytest.mark.asyncio
@pytest.mark.parametrize('failures, outcome', [(1, 'created'), (2, 'enqueue_failed')])
async def test_a_refused_wake_is_retried_and_never_raises(monkeypatch, failures, outcome):
    sent, counted = [], []

    async def blocking(pool, fn, *args):
        return fn(*args)

    def enqueue(*args):
        sent.append(args)
        if len(sent) <= failures:
            raise TimeoutError()
        counted.append('created')

    counter = SimpleNamespace(labels=lambda name: SimpleNamespace(inc=lambda: counted.append(name)))
    monkeypatch.setattr(service, 'run_blocking', blocking)
    monkeypatch.setattr(service.triggers, 'enqueue_early_name', enqueue)
    monkeypatch.setattr(metrics, 'EARLY_NAME_TASKS', counter)
    await service._wake_early_name(UID, CID, [1, 2])
    assert sent == [(UID, CID, [1, 2])] * 2 and counted == [outcome]


def test_the_same_open_row_always_plans_the_same_wake(strict, card):
    row = deepcopy(strict.rows[path(CID)])
    policy.plan_name(row)
    assert row == strict.rows[path(CID)]


def test_a_finished_card_keeps_when_its_name_was_due_and_came():
    due = make_card()[policy.EARLY_NAME]['wake'][1]
    assert policy.closed_name({'wake': [1, due]}) == {'first_due': due}
    named = {'first_due': 5, 'first_at': 6, 'wake': [2, due], 'ciphertext': 'x', 'sources': []}
    assert policy.closed_name(named) == {'first_due': 5, 'first_at': 6}
    assert policy.closed_name({'after': due}) == {}
    # Ended by hand before the quiet minute was over: no name was due.
    assert policy.closed_name({'wake': [1, due + 3600]}) == {}


@pytest.mark.asyncio
async def test_the_daily_limit_stops_new_tasks_and_retries(strict, card, monkeypatch, redis):
    task, calls = card
    sent = []
    monkeypatch.setenv('CONVERSATIONS_V3_TASKS_URL', 'https://tasks.invalid')
    # The queue takes a name once. Asking again costs nothing.
    monkeypatch.setattr(triggers, 'enqueue_named_task', lambda *args, **options: sent.append(args) or len(sent) == 1)
    wake = [task.revision, task.due]
    triggers.enqueue_early_name(UID, CID, wake)
    triggers.enqueue_early_name(UID, CID, wake)
    assert len(sent) == 2 and spent(redis) == pytest.approx(early_name_budget.TASK_USD)
    monkeypatch.setattr(early_name_budget, 'DAILY_USD', 0.0)
    before = deepcopy(strict.rows)
    triggers.enqueue_early_name(UID, CID, wake)
    await tasks.early_name(task, 1)
    assert len(sent) == 2 and not calls and strict.rows == before


@pytest.mark.asyncio
async def test_projection_during_call_preserves_both(strict, card, answer):
    task, _ = card

    def project(uid, text):
        strict.rows[path(CID)]['structured']['emoji'] = '🎉'
        return NAME

    answer(project)
    await tasks.early_name(task, 0)
    assert strict.rows[path(CID)]['structured'] == {'title': NAME[0], 'emoji': '🎉', 'overview': ''}


@pytest.mark.asyncio
async def test_gist_hidden_then_recovered_and_twenty_cumulative_new_words(strict, card):
    # A short talk: half of it is fewer than the 20-word minimum.
    task, calls = card
    await tasks.early_name(task, 0)
    for added in (19, 1):
        row = strict.rows[path(CID)]
        row['sync_content_revision'] += 1
        row['transcript_segments'][0]['text'] += 'new ' * added
        policy.plan_name(row)
        assert row['structured']['title'] == NAME[0] and not live.early_overview(UID, row)
        await tasks.early_name(request(row), 0)
        assert live.early_overview(UID, strict.rows[path(CID)]) == NAME[1]
        assert len(calls) == (1 if added == 19 else 2)


async def add_words(strict, count):
    row = strict.rows[path(CID)]
    row['sync_content_revision'] += 1
    row['transcript_segments'][0]['text'] += 'new ' * count
    policy.plan_name(row)
    await tasks.early_name(request(row), 0)
    return strict.rows[path(CID)][policy.EARLY_NAME]


@pytest.mark.asyncio
async def test_a_long_talk_is_named_again_only_after_it_doubled(strict, card):
    calls = card[1]
    strict.rows[path(CID)] = make_card(words=200)
    await tasks.early_name(request(strict.rows[path(CID)]), 0)
    # Counted from the last saved name: 200 words need 200 more, then 400 need 400 more.
    for added, named, total in ((150, 200, 1), (49, 200, 1), (1, 400, 2), (399, 400, 2), (1, 800, 3)):
        state = await add_words(strict, added)
        assert (state['words'], len(calls)) == (named, total)
        assert live.early_overview(UID, strict.rows[path(CID)]) == NAME[1]


@pytest.mark.asyncio
@pytest.mark.parametrize('outcome', ['refused', 'failed'])
async def test_an_unsaved_name_neither_counts_nor_retries_by_itself(strict, card, answer, outcome):
    calls = card[1]
    strict.rows[path(CID)] = make_card(words=200)
    await tasks.early_name(request(strict.rows[path(CID)]), 0)
    working, tried = models.early_name, []

    def broken(uid, text):
        tried.append(text)
        if outcome == 'failed':
            raise RuntimeError('synthetic')

    answer(broken)
    state = await add_words(strict, 200)
    row = strict.rows[path(CID)]
    policy.plan_name(row)
    assert len(tried) == 1 and state['words'] == 200
    assert 'wake' not in row[policy.EARLY_NAME] and row['structured']['title'] == NAME[0]
    answer(working)
    state = await add_words(strict, 1)
    assert (state['words'], len(calls)) == (401, 2)


@pytest.mark.asyncio
async def test_first_names_come_before_rewrites(strict, card, redis, monkeypatch):
    calls = card[1]
    await tasks.early_name(card[0], 0)
    line = early_name_budget.DAILY_USD * early_name_budget.REWRITE_SHARE
    assert early_name_budget.reserve(line - spent(redis)) and early_name_budget.rewrites_allowed()
    assert early_name_budget.reserve(0.01) and not early_name_budget.rewrites_allowed()

    # Past the line a due rewrite is held: no call, and the saved name and gist stay on the card.
    state = await add_words(strict, 20)
    row = strict.rows[path(CID)]
    assert (state['words'], len(calls)) == (20, 1) and 'attempt' in state and 'wake' not in state
    assert row['structured']['title'] == NAME[0] and live.early_overview(UID, row) == NAME[1]

    # A first name still goes through.
    held = deepcopy(row)
    strict.rows[path(CID)] = make_card()
    await tasks.early_name(request(strict.rows[path(CID)]), 0)
    assert len(calls) == 2 and strict.rows[path(CID)]['structured']['title'] == NAME[0]

    # Once there is budget again, the next new word brings the held rewrite.
    strict.rows[path(CID)] = held
    redis.flushall()
    state = await add_words(strict, 1)
    assert (state['words'], len(calls)) == (41, 3)

    # At the full limit neither gets a task or a model call.
    monkeypatch.setenv('CONVERSATIONS_V3_TASKS_URL', 'https://tasks.invalid')
    monkeypatch.setattr(triggers, 'enqueue_named_task', lambda *args, **options: pytest.fail('created'))
    assert early_name_budget.reserve(early_name_budget.DAILY_USD - spent(redis))
    triggers.enqueue_early_name(UID, CID, [9, 9])
    assert not early_name_budget.reserve(models.early_cost({})) and not early_name_budget.rewrites_allowed()


def test_the_series_survive_the_backend_sync_scrape_allow_list():
    config = yaml.safe_load((BACKEND / 'deploy' / 'cloud_run_gmp_backend_sync.yaml').read_text())
    rules = [rule['regex'] for rule in config['spec']['endpoints'][0]['metricRelabeling'] if rule['action'] == 'keep']
    series = [f'{name}_total' for name in ('calls', 'usd', 'tasks')]
    series += [f'delay_seconds_{suffix}' for suffix in ('bucket', 'count', 'sum')]
    for name in series:
        assert any(re.fullmatch(rule, f'omi_conversations_v3_early_name_{name}') for rule in rules), name


@pytest.mark.asyncio
async def test_move_quiet_deadline_and_deduplicate(strict, card, monkeypatch):
    task, calls = card
    sent = {}
    monkeypatch.setenv('CONVERSATIONS_V3_TASKS_URL', 'https://tasks.invalid')
    monkeypatch.setattr(
        triggers, 'enqueue_named_task', lambda queue, url, key, body, **kw: sent.setdefault(key, (body, kw))
    )
    row = strict.rows[path(CID)]
    row['sync_content_revision'] = 2
    row['finished_at'] = datetime.now(timezone.utc)
    policy.plan_name(row)
    assert request(row) == task
    await tasks.early_name(task, 0)
    await tasks.early_name(task, 0)
    assert not calls and len(sent) == 1
    ((payload, options),) = sent.values()
    assert payload['revision'] == 2 and 60 <= options['schedule_at'] - row['finished_at'].timestamp() < 61
    assert CID not in next(iter(sent))


@pytest.mark.asyncio
async def test_switch_and_missing_lane(strict, card, monkeypatch, answer):
    task, calls = card
    monkeypatch.setenv('CONVERSATIONS_V3_LIVE_TITLE', 'off')
    await tasks.early_name(task, 0)
    assert not calls and request(strict.rows[path(CID)]) == task
    monkeypatch.setenv('CONVERSATIONS_V3_LIVE_TITLE', 'on')

    class Absent(Exception):
        status_code = 404
        code = 'model_not_found'

    def fail(uid, text):
        raise Absent()

    working = models.early_name
    answer(fail)
    assert (await tasks.early_name(task, 0)).status_code == 409
    assert request(strict.rows[path(CID)]) == task
    answer(working)
    await tasks.early_name(task, 0)
    assert len(calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize('fail', [False, True])
async def test_disable_or_fail_during_call(strict, card, monkeypatch, caplog, fail, answer):
    task, calls = card

    def model(uid, text):
        calls.append(text)
        if fail:
            raise TimeoutError(CID)
        monkeypatch.setenv('CONVERSATIONS_V3_LIVE_TITLE', 'off')
        return NAME

    answer(model)
    await tasks.early_name(task, 0)
    await tasks.early_name(task, 0)
    assert CID not in caplog.text and len(calls) == 1
    assert not strict.rows[path(CID)]['structured'].get('title')


def test_word_units_and_absent_revision():
    assert policy.EARLY_NAME not in make_card(19)
    row = make_card(19)
    row['transcript_segments'][0]['text'] = '秋' * 20
    row.pop('sync_content_revision')
    policy.plan_name(row)
    assert policy.EARLY_NAME not in row
    line = row['transcript_segments'][0]
    earlier = {'text': 'First', 'start': -1, 'end': 0}
    assert policy.name_input([line, earlier, line]) == ('First\n' + '秋' * 20, 21)


def test_early_name_route_is_task_only():
    route = next(
        r
        for r in tasks.router.routes
        if r.matches({'type': 'http', 'method': 'POST', 'path': '/v1/conversations-v3/early-name'})[0] == Match.FULL
    )
    assert not route.include_in_schema
    assert tasks.verify_cloud_tasks_oidc in [dep.call for dep in route.dependant.dependencies]
