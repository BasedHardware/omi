"""One per-user vocabulary feeds STT keyterms, Modulate custom terms and notes spellings; never Soniox."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from utils import dream_vocabulary
from utils.llm import known_spellings as vocab
from utils.stt import live_session
from utils.stt import modulate_batch
from utils.stt import modulate_terms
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


def test_notes_block_uses_dream_and_people_without_extra_firestore_reads(sources):
    block = vocab.conversation_known_spellings(UID)
    for spelling in ('Multica', 'Multicast', 'Aryan Gupta'):
        assert spelling in block
    sources.preferences.assert_not_called()
    sources.memories.assert_not_called()


def test_notes_block_keeps_the_explicit_spelling_over_the_same_people_name(sources):
    # The renderer interleaves sources: without resolving first, People 'Nik' would beat explicit 'NIK'.
    sources.dream.return_value = [{'spelling': 'Omi'}, {'spelling': 'NIK'}]
    sources.people.return_value = [{'name': 'Nik'}, {'name': 'Aryan Gupta'}]
    block = vocab.conversation_known_spellings(UID)
    assert '"NIK"' in block and '"Nik"' not in block and 'Aryan Gupta' in block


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

    async def slow(*args, **kwargs):
        raise asyncio.TimeoutError  # the read outlived KEYTERMS_TIMEOUT_SECONDS (no real-clock budget in tests)

    monkeypatch.setattr(dream_vocabulary, 'run_blocking', slow)
    with patch.object(dream_vocabulary, 'record_fallback') as fallback:
        assert await dream_vocabulary.keyterms(UID, ['Omi']) == ['Omi']
    fallback.assert_called_once()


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
async def test_soniox_never_receives_vocabulary():
    # David 2026-12-14: Soniox bills context tokens per config frame, so Omi sends it no vocabulary.
    assert 'context' not in await _soniox_config()
    with pytest.raises(TypeError):
        await _soniox_config(context_terms=['Omi'])


def test_modulate_custom_terms_stay_inside_velma_limits():
    terms = ['Omi', 'Vesper Line', '', '  ', None] + [f'Term{i:04d}' + 'x' * 40 for i in range(1500)]
    kept = modulate_terms.modulate_custom_terms(terms)
    assert kept[:2] == ['Omi', 'Vesper Line'] and '' not in kept
    assert len(kept) <= modulate_terms.MODULATE_CUSTOM_TERMS_MAX
    assert len(json.dumps(kept, ensure_ascii=False)) < modulate_terms.MODULATE_CUSTOM_TERMS_MAX_CHARACTERS
    assert modulate_terms.modulate_config(None) is None and modulate_terms.modulate_config(['', ' ']) is None
    assert json.loads(modulate_terms.modulate_config(['Zoë'])) == {'custom_terms': ['Zoë']}


async def _modulate_batch_request(monkeypatch, **kwargs) -> dict:
    import httpx

    monkeypatch.setenv('MODULATE_API_KEY', 'synthetic-not-a-key')
    monkeypatch.setenv('STT_PRERECORDED_VENDOR_FAIL_FAST', 'false')
    seen = {}

    def handler(request):
        seen['body'] = request.content.decode('latin-1')
        body = {
            'text': 'synthetic',
            'duration_ms': 1000,
            'utterances': [{'text': 'hi', 'start_ms': 0, 'duration_ms': 500, 'speaker': 1}],
        }
        return httpx.Response(200, json=body)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await modulate_batch.modulate_batch_async(b'\0\0' * 16000, language='ar', client=client, **kwargs)
    return seen


@pytest.mark.asyncio
async def test_modulate_batch_request_payload_carries_custom_terms(monkeypatch):
    seen = await _modulate_batch_request(monkeypatch, custom_terms=['Omi', 'Vesper Line'])
    assert 'name="config"' in seen['body'] and '{"custom_terms": ["Omi", "Vesper Line"]}' in seen['body']
    assert 'name="speaker_diarization"' in seen['body']
    assert 'name="config"' not in (await _modulate_batch_request(monkeypatch))['body']


@pytest.mark.asyncio
@pytest.mark.parametrize('service', ['modulate', 'soniox'])
@pytest.mark.parametrize('switch', ['true', 'false'])
async def test_batch_provider_stage_sends_the_vocabulary_to_modulate_only(sources, monkeypatch, service, switch):
    from config.batch_pipeline import Priority
    from utils.batch_pipeline import provider_stt
    from utils.batch_pipeline.contracts import WorkItem

    monkeypatch.setenv('DREAM_AGENT_VOCABULARY_STT', switch)
    seen = []

    async def vendor(service, wav, duration, language, custom_terms=None, *, language_hint=None):
        seen.append(custom_terms)
        return [{'text': 'synthetic', 'timestamp': [0.0, 1.0], 'speaker': 'SPEAKER_01'}], 'ar'

    monkeypatch.setattr(provider_stt, '_vendor_words', vendor)
    item = WorkItem('unit', UID, 1700000000.0, 'gs://synthetic/pcm', 2.0, Priority.FRESH)
    inspected = (b'\0\0' * 16000 * 2, 2.0, [{'start': 0.0, 'end': 2.0}])
    await provider_stt.transcribe_async(item, 'ar', inspected, service=service)
    if service == 'soniox':
        assert seen == [None]
    elif switch == 'false':
        assert seen == [[]]
    else:
        assert seen[0][:3] == ['Vesper Line', 'Nik', 'Multica'] and 'Aryan Gupta' in seen[0]


@pytest.mark.asyncio
async def test_slow_batch_vocabulary_sends_no_terms(monkeypatch):
    monkeypatch.delenv('DREAM_AGENT_VOCABULARY_STT', raising=False)

    async def slow(*args, **kwargs):
        raise asyncio.TimeoutError  # the read outlived KEYTERMS_TIMEOUT_SECONDS (no real-clock budget in tests)

    monkeypatch.setattr(dream_vocabulary, 'run_blocking', slow)
    with patch.object(dream_vocabulary, 'record_fallback') as fallback:
        assert await dream_vocabulary.batch_custom_terms(UID) == []
    assert fallback.call_args.kwargs['component'] == 'batch_provider_stt'


@pytest.mark.asyncio
@pytest.mark.parametrize('terms', [['Omi', 'Vesper Line'], None])
async def test_live_modulate_sends_custom_terms_as_the_first_frame(monkeypatch, terms):
    ws = AsyncMock()
    with (
        patch.object(st.websockets, 'connect', new=AsyncMock(return_value=ws)),
        patch.object(st, 'SafeModulateSocket', MagicMock()) as socket,
        patch.dict('os.environ', {'MODULATE_API_KEY': 'synthetic-key'}),
    ):
        await st.process_audio_modulate(lambda _s: None, 16000, 'en', custom_terms=terms)
    if terms:
        assert json.loads(ws.send.await_args.args[0]) == {'custom_terms': terms}
        socket.assert_called_once()  # audio only starts once the config frame is sent
    else:
        ws.send.assert_not_awaited()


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
async def test_managed_live_session_sends_the_vocabulary_to_modulate_not_soniox(monkeypatch, switch):
    monkeypatch.setenv('DREAM_AGENT_VOCABULARY_STT', switch)
    monkeypatch.setenv('SONIOX_API_KEY', 'synthetic')
    monkeypatch.setenv('MODULATE_API_KEY', 'synthetic')
    monkeypatch.setattr(live_session, 'should_initialize_vad_gate', lambda **kwargs: False)
    monkeypatch.setattr(
        live_session, 'keyterms', AsyncMock(side_effect=lambda uid, existing: [*existing, 'Multica', 'Aryan Gupta'])
    )
    seen = {}

    def connect(name):
        async def fake(*args, **kwargs):
            seen[name] = kwargs
            return SimpleNamespace(is_connection_dead=False, finish=lambda: None)

        return fake

    monkeypatch.setattr(st, 'process_audio_soniox', connect('soniox'))
    monkeypatch.setattr(live_session, 'connect_modulate', connect('modulate'))
    monkeypatch.setattr(st, 'stt_service_models', ['soniox'])
    monkeypatch.setattr(st, 'modulate_is_configured_fallback', lambda language: True)

    async def chain(*, connect_soniox, connect_modulate, **kwargs):
        # The configured chain dials both legs through the session's own constructors.
        await connect_soniox()
        return await connect_modulate(), st.STTService.modulate

    monkeypatch.setattr(st, 'connect_stt_socket_with_fallback', chain)
    socket = await live_session.LiveChainSession(_receiver()).connect(16000)
    socket.finish()
    assert 'context_terms' not in seen['soniox']
    expected = ['Omi', 'Vesper Line', 'Multica', 'Aryan Gupta'] if switch == 'true' else None
    assert seen['modulate'] == {'custom_terms': expected}
