"""Synthetic speech through the quiet task and the live read model."""

import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from starlette.routing import Match

from database import conversations_v3 as store, conversations_v3_live as live
from database.account_deletion_marker import ACCOUNT_DELETION_COLLECTION
from routers import conversations_v3_tasks as tasks
from tests.unit.test_conversations_v3_claim_growth import strict, owners_import, path, UID  # noqa: F401
from utils import encryption
from utils.conversations import llm_input_dedupe as dedupe
from utils.conversations.v3 import metrics, models, policy, triggers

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


def request(row):
    revision, due = row[policy.EARLY_NAME]['wake']
    return tasks.EarlyNameRequest(uid=UID, cid=CID, revision=revision, due=due)


@pytest.fixture
def card(strict, monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_LIVE_TITLE', 'on')
    monkeypatch.setattr(store, 'encrypt', encryption.encrypt)
    strict.rows[path(CID)] = make_card()
    calls = []

    async def blocking(pool, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    monkeypatch.setattr(tasks, 'run_blocking', blocking)
    monkeypatch.setattr(models, 'early_name', lambda uid, text: calls.append(text) or NAME)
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
async def test_transaction_fences(strict, card, change, during, monkeypatch):
    task, calls = card

    def change_card(uid, text):
        calls.append(text)
        strict.rows[path(CID)].update(change)
        return NAME

    if during:
        monkeypatch.setattr(models, 'early_name', change_card)
    else:
        strict.rows[path(CID)].update(change)
    await tasks.early_name(task)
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
    await tasks.early_name(task)
    await tasks.early_name(task)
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
async def test_new_words_during_call_and_overlapping_delivery(strict, card, monkeypatch):
    task, calls = card

    def move(uid, text):
        calls.append(text)
        row = strict.rows[path(CID)]
        assert not store.update_early_name(UID, CID, [1, task.due])
        row['sync_content_revision'] = 2
        row['transcript_segments'][0]['text'] += 'more ' * 22
        policy.plan_name(row)
        return NAME

    monkeypatch.setattr(models, 'early_name', move)
    await tasks.early_name(task)
    assert len(calls) == 1
    row = strict.rows[path(CID)]
    assert not row['structured'].get('title') and request(row).revision == 2


@pytest.mark.asyncio
async def test_go_or_python_pending_source_blocks_publication(strict, card, monkeypatch):
    task, _ = card
    strict.rows[path(CID)]['v3_recording_ids'] = ['source']
    source = {'recording': True, 'v3_pending': True, 'sync_content_revision': 1}
    strict.rows[path('source')] = source
    policy.plan_name(strict.rows[path(CID)], {'source': source})
    calls = []
    source['sync_content_revision'] = 2
    assert (await tasks.early_name(task)).status_code == 409
    assert not card[1]
    source['sync_content_revision'] = 1

    def landed(uid, text):
        calls.append(text)
        strict.rows[path('source')]['sync_content_revision'] += 1
        return NAME

    monkeypatch.setattr(models, 'early_name', landed)
    await tasks.early_name(task)
    assert len(calls) == 1
    assert not strict.rows[path(CID)]['structured'].get('title')


@pytest.mark.asyncio
async def test_projection_during_call_preserves_both(strict, card, monkeypatch):
    task, _ = card

    def project(uid, text):
        strict.rows[path(CID)]['structured']['emoji'] = '🎉'
        return NAME

    monkeypatch.setattr(models, 'early_name', project)
    await tasks.early_name(task)
    assert strict.rows[path(CID)]['structured'] == {'title': NAME[0], 'emoji': '🎉', 'overview': ''}


@pytest.mark.asyncio
async def test_gist_hidden_then_recovered_and_twenty_cumulative_new_words(strict, card):
    task, calls = card
    await tasks.early_name(task)
    for added in (19, 1):
        row = strict.rows[path(CID)]
        row['sync_content_revision'] += 1
        row['transcript_segments'][0]['text'] += 'new ' * added
        policy.plan_name(row)
        assert row['structured']['title'] == NAME[0] and not live.early_overview(UID, row)
        await tasks.early_name(request(row))
        assert live.early_overview(UID, strict.rows[path(CID)]) == NAME[1]
        assert len(calls) == (1 if added == 19 else 2)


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
    await tasks.early_name(task)
    await tasks.early_name(task)
    assert not calls and len(sent) == 1
    ((payload, options),) = sent.values()
    assert payload['revision'] == 2 and 60 <= options['schedule_at'] - row['finished_at'].timestamp() < 61
    assert CID not in next(iter(sent))


@pytest.mark.asyncio
async def test_switch_and_missing_lane(strict, card, monkeypatch):
    task, calls = card
    monkeypatch.setenv('CONVERSATIONS_V3_LIVE_TITLE', 'off')
    await tasks.early_name(task)
    assert not calls and request(strict.rows[path(CID)]) == task
    monkeypatch.setenv('CONVERSATIONS_V3_LIVE_TITLE', 'on')

    class Absent(Exception):
        status_code = 404
        code = 'model_not_found'

    with monkeypatch.context() as patch:

        def fail(uid, text):
            raise Absent()

        patch.setattr(models, 'early_name', fail)
        assert (await tasks.early_name(task)).status_code == 409
    assert request(strict.rows[path(CID)]) == task
    await tasks.early_name(task)
    assert len(calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize('fail', [False, True])
async def test_disable_or_fail_during_call(strict, card, monkeypatch, caplog, fail):
    task, calls = card

    def model(uid, text):
        calls.append(text)
        if fail:
            raise TimeoutError(CID)
        monkeypatch.setenv('CONVERSATIONS_V3_LIVE_TITLE', 'off')
        return NAME

    monkeypatch.setattr(models, 'early_name', model)
    await tasks.early_name(task)
    await tasks.early_name(task)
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


def test_short_early_input_needs_no_tokenizer_download(monkeypatch):
    def offline(name):
        pytest.fail('unexpected tokenizer load')

    monkeypatch.setattr(models.tiktoken, 'get_encoding', offline)
    text = '秋' * 2000
    assert models.early_excerpt(text) == text
    assert NAME[0] in models.prefer_early_name([], NAME[0])[0][1]


@pytest.mark.parametrize(
    'content, expected',
    [
        (
            'One two three four five six seven eight\n\n' + 'g' * 90,
            ('One two three four five six seven eight', 'g' * 90),
        ),
        ('A title\n' + 'g' * 161, None),
        ('t' * 121 + '\nA gist', None),
        ('Listening…\nA gist', None),
        ('Only a title', None),
        ('A title\nA gist\nAnother line', None),
    ],
)
def test_a_slightly_long_answer_is_kept(monkeypatch, content, expected):
    response = SimpleNamespace(content=content, response_metadata={'finish_reason': 'stop'})
    model = SimpleNamespace(invoke=lambda messages: response)
    gateway = SimpleNamespace(bind=lambda **options: model)
    monkeypatch.setattr(models, 'get_or_create_omi_gateway_llm', lambda *args, **options: gateway)
    assert models.early_name(UID, 'words') == expected


def test_the_finished_card_gets_the_whole_early_title():
    title = 'Planning the spring garden with raised beds and a new drip line'
    assert json.loads(models.prefer_early_name([], title)[0][1].split('data: ')[1]) == title


def test_new_lane_input_cost_and_notes_fingerprint(monkeypatch):
    class Encoder:
        @staticmethod
        def encode_ordinary(text):
            return text.split()

        @staticmethod
        def decode(tokens, errors):
            return ' '.join(tokens)

    def encoding(name):
        assert name == 'o200k_base'
        return Encoder()

    monkeypatch.setattr(models.tiktoken, 'get_encoding', encoding)
    encoder = encoding('o200k_base')
    text = 'Beginning ' + '秋 ' * 7000 + 'end'
    tokens = encoder.encode_ordinary(text)
    assert len(tokens) > 6000
    full = ' word' * 6000
    assert len(encoder.encode_ordinary(full)) == 6000
    assert models.early_excerpt(full) == full

    class Model:
        def bind(self, **options):
            assert options == {'reasoning_effort': 'none', 'max_completion_tokens': 80}
            return self

        def invoke(self, messages):
            prompt, excerpt = (value for _, value in messages)
            if excerpt == full:
                return SimpleNamespace(content='\n'.join(NAME), response_metadata={'finish_reason': 'stop'})
            assert excerpt.startswith('Beginning') and excerpt.endswith('end')
            assert excerpt == encoder.decode(tokens[:3000], errors='ignore') + '\n…\n' + encoder.decode(
                tokens[-3000:], errors='ignore'
            )
            assert len(encoder.encode_ordinary(prompt + excerpt)) + 64 <= models.EARLY_NAME_INPUT
            return SimpleNamespace(content='\n'.join(NAME), response_metadata={'finish_reason': 'stop'})

    def gateway(lane, *, options, feature):
        assert lane == 'omi:auto:conversation-v3-early-name' and options['max_retries'] == 0
        return Model()

    monkeypatch.setattr(models, 'get_or_create_omi_gateway_llm', gateway)
    assert models.early_cost({}) == pytest.approx(0.000660)
    assert models.early_cost({'prompt_tokens': 300, 'completion_tokens': 30}) == pytest.approx(0.000045)
    assert models.early_name(UID, full) == NAME
    for stable in (True, False):
        monkeypatch.setattr(dedupe, 'noise_skip_enabled', lambda: stable)
        before = dedupe.fingerprint('notes', {'input': 'words'})
        assert models.early_name(UID, text) == NAME
        read = Path.read_bytes

        def without_lane(file):
            data = read(file)
            return data.replace(b'conversation_v3_early_name', b'').replace(b'conversation-v3-early-name', b'')

        with monkeypatch.context() as patch:
            patch.setattr(Path, 'read_bytes', without_lane)
            dedupe.routing_digest.cache_clear()
            dedupe._legacy_implementation_digest.cache_clear()
            assert dedupe.fingerprint('notes', {'input': 'words'}) == before
    assert NAME[0] in models.prefer_early_name([], NAME[0])[0][1]


def test_early_name_route_is_task_only():
    route = next(
        r
        for r in tasks.router.routes
        if r.matches({'type': 'http', 'method': 'POST', 'path': '/v1/conversations-v3/early-name'})[0] == Match.FULL
    )
    assert not route.include_in_schema
    assert tasks.verify_cloud_tasks_oidc in [dep.call for dep in route.dependant.dependencies]
