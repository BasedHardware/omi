"""One per-user vocabulary feeds live STT keyterms, Soniox context terms and notes spellings."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from utils import dream_vocabulary
from utils.llm import known_spellings as vocab
from utils.stt import live_session
from utils.stt import soniox
from utils.stt import streaming as st

UID = 'synthetic-owner'

# Synthetic memories shaped like the 2026-12-14 owner-week evidence export
# (content plus capture flags); no real owner text.
MEMORIES = [
    {'content': 'The owner tracks Quorbi Line releases with Zev every week.'},
    {'content': 'Zev wants the Quorbi Line replay tools to stay simple.'},
    {'content': 'Plodex is a recorder the owner compared once.'},
    {'content': 'The owner said Velto Board decides routine work.', 'manually_added': True},
    {'content': 'Before the trip the owner packed a Grinlo X4 camera and the Grinlo X4 strap.'},
    {'content': 'A locked note about Secretco and Secretco again.', 'is_locked': True},
    {'content': 'A rejected guess about Wrongly Heard and Wrongly Heard.', 'user_review': False},
    {'content': 'Monday the owner met Zev about Quorbi Line on Monday.'},
]


@pytest.fixture
def no_cache(monkeypatch):
    store = {}
    monkeypatch.setattr(vocab.redis_db, 'get_generic_cache', lambda path: store.get(path))
    monkeypatch.setattr(vocab.redis_db, 'set_generic_cache', lambda path, data, ttl: store.__setitem__(path, data))
    return store


@pytest.fixture
def sources(monkeypatch, no_cache):
    monkeypatch.delenv('USER_VOCABULARY_MEMORY_SEED', raising=False)
    reads = SimpleNamespace(
        preferences=MagicMock(return_value={'vocabulary': ['Vesper Line', 'Nik']}),
        dream=MagicMock(return_value=[{'spelling': 'Multica', 'aliases': ['Multicast']}]),
        people=MagicMock(return_value=[{'name': 'Aryan Gupta'}, {'name': 'nik'}]),
        memories=MagicMock(return_value=[{'spelling': 'Quorbi Line'}, {'spelling': 'Zev'}]),
    )
    monkeypatch.setattr(vocab, 'get_user_transcription_preferences', reads.preferences)
    monkeypatch.setattr(vocab.dream_store, 'vocabulary', reads.dream)
    monkeypatch.setattr(vocab, '_people_spellings', reads.people)
    monkeypatch.setattr(vocab, '_memory_terms', reads.memories)
    monkeypatch.setattr(vocab, 'read_people_generation', lambda client, uid: None)
    monkeypatch.setattr(vocab, 'get_firestore_client', lambda: 'synthetic-client')
    return reads


def test_memory_terms_need_two_memories_or_user_authorship_and_skip_sentence_starts():
    terms = vocab.memory_terms(MEMORIES)
    assert terms[:2] == ['Quorbi Line', 'Zev']
    assert 'Velto Board' in terms  # one memory, but the user wrote it
    # A single machine-written memory is not evidence, however often it repeats a term.
    assert 'Plodex' not in terms and 'Grinlo X4' not in terms
    assert not {'Secretco', 'Wrongly Heard', 'Monday', 'The', 'Before', 'A'} & set(terms)


def test_memory_terms_count_memories_not_mentions():
    assert vocab.memory_terms([{'content': 'We met Taro and Taro again.'}]) == []
    assert vocab.memory_terms([{'content': 'We met Taro.'}, {'content': 'Then saw Taro.'}]) == ['Taro']


def test_terms_put_explicit_overrides_first_dedupe_casefold_and_cap(sources):
    vocabulary = vocab.user_vocabulary(UID, ['Omi', 'Vesper Line', 'Nik'], component='stt_live_session')
    terms = vocabulary.terms()
    assert terms[:4] == ['Omi', 'Vesper Line', 'Nik', 'Multica']
    # The People row 'nik' loses to the explicit spelling; People and memory nouns interleave.
    assert terms[4:] == ['Aryan Gupta', 'Quorbi Line', 'Zev']
    sources.preferences.assert_not_called()  # the live caller passes the preferences it already read
    many = vocab.UserVocabulary(explicit=[{'spelling': f'Term {i}'} for i in range(150)] + [{'spelling': 'x' * 51}])
    assert len(many.terms()) == vocab.MAX_VOCABULARY_TERMS
    assert all(len(term) <= vocab.MAX_TERM_CHARACTERS for term in many.terms())


def test_notes_block_reads_the_same_sources(sources):
    block = vocab.conversation_known_spellings(UID)
    for spelling in ('Vesper Line', 'Multica', 'Multicast', 'Aryan Gupta', 'Quorbi Line'):
        assert spelling in block
    sources.preferences.assert_called_once_with(UID)


def test_memory_seed_kill_switch_skips_the_memory_read(sources, monkeypatch):
    monkeypatch.setenv('USER_VOCABULARY_MEMORY_SEED', 'false')
    vocabulary = vocab.user_vocabulary(UID, [], component='stt_live_session')
    assert vocabulary.memory == []
    sources.memories.assert_not_called()
    assert 'Aryan Gupta' in vocabulary.terms()


def test_shared_people_are_fenced_by_the_people_generation_and_memories_stay_fresh(sources, no_cache, monkeypatch):
    generation = MagicMock(return_value=(1, 'synthetic-update-1'))
    monkeypatch.setattr(vocab, 'read_people_generation', generation)
    monkeypatch.setattr(vocab, 'get_firestore_client', lambda: 'synthetic-client')

    def connect():
        return vocab.user_vocabulary(UID, ['Omi'], component='stt_live_session', shared_seed=True).terms()

    for _ in range(3):
        assert 'Aryan Gupta' in connect()
    assert sources.people.call_count == 1
    # A rejected or locked memory must not outlive its write, so memories are never shared.
    assert sources.memories.call_count == sources.dream.call_count == 3
    # Dismissing or renaming a person bumps the generation: the next connect reads People again.
    generation.return_value = (2, 'synthetic-update-2')
    sources.people.return_value = [{'name': 'nik'}]
    assert 'Aryan Gupta' not in connect()
    assert sources.people.call_count == 2
    # No readable generation never authorizes reuse.
    generation.return_value = None
    connect()
    connect()
    assert sources.people.call_count == 4
    assert all(path.startswith('user_vocabulary_people:v1:') for path in no_cache)


def test_a_failed_source_degrades_to_the_others(sources):
    sources.dream.side_effect = RuntimeError('synthetic outage')
    with patch.object(vocab, 'record_fallback') as fallback:
        terms = vocab.user_vocabulary(UID, ['Omi'], component='stt_live_session').terms()
    assert terms == ['Omi', 'Aryan Gupta', 'Quorbi Line', 'nik', 'Zev']
    fallback.assert_called_once()


def test_memory_reader_uses_a_bounded_budgeted_read(monkeypatch):
    service = MagicMock()
    service.read.return_value = [SimpleNamespace(dict=lambda row=row: row) for row in MEMORIES]
    monkeypatch.setattr(vocab, 'MemoryService', MagicMock(return_value=service))
    monkeypatch.setattr(vocab, 'get_firestore_client', lambda: 'synthetic-client')
    rows = vocab._memory_terms(UID)
    assert rows[0] == {'spelling': 'Quorbi Line'}
    kwargs = service.read.call_args.kwargs
    assert kwargs['limit'] == vocab.MAX_MEMORIES_READ and kwargs['budget'] is not None


@pytest.mark.asyncio
async def test_keyterms_kill_switch_returns_the_callers_terms_without_reads(sources, monkeypatch):
    monkeypatch.setenv('DREAM_AGENT_VOCABULARY_STT', 'false')
    assert await dream_vocabulary.keyterms(UID, ['Omi']) == ['Omi']
    sources.dream.assert_not_called()


@pytest.mark.asyncio
async def test_keyterms_default_on_returns_the_unified_vocabulary(sources, monkeypatch):
    monkeypatch.delenv('DREAM_AGENT_VOCABULARY_STT', raising=False)
    terms = await dream_vocabulary.keyterms(UID, ['Omi', 'Vesper Line'])
    assert terms[:3] == ['Omi', 'Vesper Line', 'Multica'] and 'Aryan Gupta' in terms


@pytest.mark.asyncio
async def test_slow_vocabulary_never_holds_a_connect(monkeypatch):
    monkeypatch.delenv('DREAM_AGENT_VOCABULARY_STT', raising=False)
    monkeypatch.setattr(dream_vocabulary, 'KEYTERMS_TIMEOUT_SECONDS', 0.01)

    async def slow(*args, **kwargs):
        await asyncio.sleep(1)

    monkeypatch.setattr(dream_vocabulary, 'run_blocking', slow)
    with patch.object(dream_vocabulary, 'record_fallback') as fallback:
        assert await dream_vocabulary.keyterms(UID, ['Omi']) == ['Omi']
    fallback.assert_called_once()


def test_soniox_context_terms_keep_leading_terms_inside_the_budget():
    terms = ['Omi', 'Vesper Line'] + [f'Term{i:03d}' for i in range(100)]
    kept = soniox.soniox_context_terms(terms)
    assert kept[:2] == ['Omi', 'Vesper Line']
    assert sum(len(term) for term in kept) <= soniox.SONIOX_CONTEXT_TERMS_MAX_CHARACTERS
    assert soniox.soniox_context_terms(None) == [] == soniox.soniox_context_terms(['', '  '])


async def _soniox_config(**kwargs) -> dict:
    ws = AsyncMock()
    with (
        patch.object(st.websockets, 'connect', new=AsyncMock(return_value=ws)),
        patch.object(st, 'SafeSonioxSocket', MagicMock()),
        patch.dict('os.environ', {'SONIOX_API_KEY': 'synthetic-key'}),
    ):
        await soniox.process_audio_soniox(lambda _s: None, 16000, 'en', **kwargs)
    return json.loads(ws.send.await_args.args[0])


@pytest.mark.asyncio
async def test_live_soniox_request_payload_carries_context_terms():
    config = await _soniox_config(context_terms=['Omi', 'Vesper Line', 'Multica'])
    assert config['context'] == {'terms': ['Omi', 'Vesper Line', 'Multica']}
    assert 'context' not in await _soniox_config()


def _receiver():
    return SimpleNamespace(
        host=SimpleNamespace(
            request=SimpleNamespace(uid=UID),
            language='en',
            stt_language='en',
            multi_lang_enabled=False,
            language_profile=None,
            stt_model='soniox',
            stt_service=st.STTService.soniox,
            vocabulary=['Omi', 'Vesper Line'],
        ),
        _stt_failed_providers=set(),
        vad_gate=None,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize('switch', ['true', 'false'])
async def test_managed_live_session_sends_the_vocabulary_to_soniox(monkeypatch, switch):
    monkeypatch.setenv('DREAM_AGENT_VOCABULARY_STT', switch)
    monkeypatch.setenv('SONIOX_API_KEY', 'synthetic')
    monkeypatch.setattr(st, 'stt_service_models', ['soniox'])
    monkeypatch.setattr(live_session, 'should_initialize_vad_gate', lambda **kwargs: False)
    monkeypatch.setattr(
        live_session, 'keyterms', AsyncMock(side_effect=lambda uid, existing: [*existing, 'Multica', 'Aryan Gupta'])
    )
    seen = []

    async def connect(*args, **kwargs):
        seen.append(kwargs.get('context_terms'))
        return SimpleNamespace(is_connection_dead=False, finish=lambda: None)

    monkeypatch.setattr(st, 'process_audio_soniox', connect)
    socket = await live_session.LiveChainSession(_receiver()).connect(16000)
    socket.finish()
    expected = ['Omi', 'Vesper Line', 'Multica', 'Aryan Gupta'] if switch == 'true' else None
    assert seen == [expected]
