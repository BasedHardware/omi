"""The early name's model call: input, answer, cost and the daily limit."""

import json
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import fakeredis
import pytest

from database import early_name_budget
from utils.conversations import llm_input_dedupe as dedupe
from utils.conversations.v3 import models

UID = 'synthetic'
NAME = ('Planning the release', 'Ship in October.')


@pytest.fixture(autouse=True)
def redis(monkeypatch):
    client = fakeredis.FakeRedis()
    monkeypatch.setattr(early_name_budget, '_client', client)
    return client


@pytest.fixture(autouse=True)
def deleting(monkeypatch):
    accounts = set()
    monkeypatch.setattr(models, 'account_deletion_blocks_user_work', lambda uid, *, fresh: fresh and uid in accounts)
    return accounts


@pytest.fixture
def gateway(monkeypatch):
    return partial(monkeypatch.setattr, models, 'get_or_create_omi_gateway_llm')


def spent(client):
    return sum(float(client.get(key)) for key in client.keys(early_name_budget.DAY_PREFIX + '*'))


def test_polls_have_their_own_limit(monkeypatch, redis):
    monkeypatch.setattr(early_name_budget, 'POLLS_USD', 2.5 * early_name_budget.POLL_USD)
    assert [early_name_budget.allow_poll() for _ in range(3)] == [True, True, False]
    assert not spent(redis) and early_name_budget.reserve(0.1)
    assert early_name_budget.DAILY_USD + early_name_budget.POLLS_USD <= 9.5


def test_the_daily_limit_stops_calls(monkeypatch, gateway):
    monkeypatch.setattr(early_name_budget, 'DAILY_USD', 0.0)

    def refuse(*args, **options):
        pytest.fail('a model call past the limit')

    gateway(refuse)
    assert models.early_name(UID, 'words') is None


def test_calls_in_flight_never_pass_the_limit(monkeypatch, redis):
    monkeypatch.setattr(early_name_budget, 'DAILY_USD', 0.002)
    each = models.early_cost({}) + early_name_budget.NAME_USD
    days = [early_name_budget.reserve(each) for _ in range(4)]
    assert [bool(day) for day in days] == [True, True, False, False]
    early_name_budget.give_back(days[0], each)
    assert early_name_budget.reserve(each) and spent(redis) <= 0.002


@pytest.mark.parametrize('case', ['paid', 'unknown', 'absent'])
def test_the_reservation_settles_to_what_was_spent(redis, gateway, case):
    class Absent(Exception):
        status_code = 404
        code = 'model_not_found'

    def invoke(messages):
        if case == 'paid':
            usage = {'prompt_tokens': 300, 'completion_tokens': 30}
            metadata = {'finish_reason': 'stop', 'token_usage': usage}
            return SimpleNamespace(content='\n'.join(NAME), response_metadata=metadata)
        raise Absent() if case == 'absent' else TimeoutError()

    client = SimpleNamespace(bind=lambda **options: SimpleNamespace(invoke=invoke))
    gateway(lambda *args, **options: client)
    if case == 'paid':
        assert models.early_name(UID, 'words') == NAME
    else:
        with pytest.raises(Exception):
            models.early_name(UID, 'words')
    cost = {'paid': 0.000045, 'unknown': models.early_cost({}), 'absent': 0}[case]
    assert spent(redis) == pytest.approx(cost + early_name_budget.NAME_USD)


def test_no_transcript_leaves_after_deletion_began(redis, gateway, deleting):
    client = SimpleNamespace(bind=lambda **options: pytest.fail('sent a transcript'))
    gateway(lambda *args, **options: client)
    deleting.add(UID)
    assert models.early_name(UID, 'words') is None
    assert spent(redis) == pytest.approx(early_name_budget.NAME_USD)


def test_no_name_when_the_budget_cannot_be_read(monkeypatch, caplog):
    monkeypatch.setattr(early_name_budget, '_client', SimpleNamespace(eval=lambda *args: 1 / 0))
    assert early_name_budget.reserve(0.1) is None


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
def test_a_slightly_long_answer_is_kept(gateway, content, expected):
    response = SimpleNamespace(content=content, response_metadata={'finish_reason': 'stop'})
    model = SimpleNamespace(invoke=lambda messages: response)
    client = SimpleNamespace(bind=lambda **options: model)
    gateway(lambda *args, **options: client)
    assert models.early_name(UID, 'words') == expected


def test_the_finished_card_gets_the_whole_early_title():
    title = 'Planning the spring garden with raised beds and a new drip line'
    assert json.loads(models.prefer_early_name([], title)[0][1].split('data: ')[1]) == title


def test_new_lane_input_cost_and_notes_fingerprint(monkeypatch, gateway):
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

    def connect(lane, *, options, feature):
        assert lane == 'omi:auto:conversation-v3-early-name' and options['max_retries'] == 0
        return Model()

    gateway(connect)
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
