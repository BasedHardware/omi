"""Memory source guard and claim dedupe: only corroborated facts about a person, each stored once.

The memory contents below are the wording of real incident memories (2026-12-09..12): game specs dictated to
an agent, "lives in the Netherlands" from one garbled 2-second segment, Instagram stored twice and a five vs six
months tenure.
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from config.memory_l1_admission import MEMORY_CLAIM_DEDUPE_ENV, MEMORY_SOURCE_GUARD_ENV
from models.conversation import Conversation
from models.memory_apply import MemoryControlState, _materialize_memory_item
from models.memory_contracts import DurableMemoryPatch
from models.transcript_segment import TranscriptSegment
from tests.support.memory_process_conversation import pc  # noqa: F401 - pytest fixture
from utils.conversations import l1_admission, quality_levers, transcript_for_llm
from utils.memory import canonical_memory_adapter

GAME_SPECS = [
    "The game should allow gates to be built over walls and refund the wall's cost.",
    'Resource routing needs more engaging mechanics for constraining resource flows.',
    'Alien pathfinding should feel more organic and less dependent on apparent checkpoints or relays.',
    'The game should make buildings consume inputs as well as produce outputs, so players must plan logistics.',
]
NETHERLANDS = 'David lives in the Netherlands.'
INSTAGRAM_FIRST = 'David says he does not use Instagram.'
INSTAGRAM_AGAIN = (
    'David does not use Instagram and said he refuses to use it, partly because he sees social-platform '
    'algorithms as competing against human attention and biology.'
)
TENURE_FIVE = (
    'David said he joined the company about five months ago; the company had been around for about two years, '
    'and he described the small team as three people who consider themselves founding team members.'
)
TENURE_SIX = (
    'David joined the company about six months ago; the company had been operating for about two years, '
    'and he did not found it.'
)


@pytest.fixture(autouse=True)
def guards_on(monkeypatch):
    for name in (MEMORY_SOURCE_GUARD_ENV, MEMORY_CLAIM_DEDUPE_ENV, 'CONVERSATIONS_V3_MEMORY_HYGIENE'):
        monkeypatch.delenv(name, raising=False)


def dropped(reason):
    return quality_levers.MEMORY_GATE_DROPPED.labels(reason=reason)._value.get()


def gate(monkeypatch, recent=()):
    rows = [{'content': content, 'conversation_id': f'older-{i}'} for i, content in enumerate(recent)]
    monkeypatch.setattr(quality_levers.memories_db, 'get_non_filtered_memories', lambda uid, **kw: rows)
    return quality_levers.MemoryGate('synthetic', 'current', None)


def owner_said(content):
    return {'content': content, 'capture_context': {'attribution': 'user_spoken'}}


def seg(sid, start, end, text='words', is_user=True):
    return SimpleNamespace(id=sid, start=start, end=end, text=text, is_user=is_user)


# --- voice work -----------------------------------------------------------------------------------------------


def voice_card(**fields):
    words = ' '.join(['word'] * 80)
    segment = TranscriptSegment(id='s', text=words, is_user=True, start=0.0, end=40.0)
    return Conversation(
        id='voice',
        created_at=datetime(2026, 12, 12, tzinfo=timezone.utc),
        started_at=datetime(2026, 12, 12, tzinfo=timezone.utc),
        finished_at=datetime(2026, 12, 12, 0, 5, tzinfo=timezone.utc),
        source='omi',
        structured={'title': 'Factory game feedback'},
        transcript_segments=[segment],
        **fields,
    )


def test_voice_work_dictation_yields_no_personal_memory(monkeypatch):
    assert l1_admission.skip_reason(voice_card(kind='voice_work')) == l1_admission.VOICE_WORK
    assert l1_admission.skip_reason(voice_card(kind='conversation')) is None
    assert l1_admission.skip_reason(voice_card()) is None
    # A card the owner kept by hand still extracts.
    assert l1_admission.skip_reason(voice_card(kind='voice_work', starred=True)) is None
    monkeypatch.setenv(MEMORY_SOURCE_GUARD_ENV, 'false')
    assert l1_admission.skip_reason(voice_card(kind='voice_work')) is None


# --- specs ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize('content', GAME_SPECS)
def test_a_spec_that_names_no_person_is_not_a_memory(monkeypatch, content):
    before = dropped('spec')
    # The incident memories were bound to the owner's voice: owner speech alone does not make a spec a fact.
    assert gate(monkeypatch).drop(owner_said(content), 'third_party', user_name='David')
    assert dropped('spec') == before + 1


@pytest.mark.parametrize(
    'content',
    [
        'David should renew his passport before March.',
        'The User should avoid dairy.',
        'He must take his medication with food.',
        'Our team should ship the release on Friday.',
        'The game is set on a frozen moon.',  # no prescription
    ],
)
def test_a_prescription_about_a_person_or_a_plain_fact_is_kept(monkeypatch, content):
    assert not gate(monkeypatch).drop(owner_said(content), 'user', user_name='David Zhang')


# --- identity corroboration -------------------------------------------------------------------------------------


def test_one_two_second_segment_cannot_make_a_residence_fact(monkeypatch):
    before = dropped('uncorroborated_identity')
    fragment = [seg('1197f94a', 564.7, 566.7, "Get I'm living in the Netherlands so I don't")]
    assert gate(monkeypatch).drop(owner_said(NETHERLANDS), 'unknown', user_name='David', evidence_segments=fragment)
    assert dropped('uncorroborated_identity') == before + 1


@pytest.mark.parametrize(
    ('content', 'subject', 'segments', 'kept'),
    [
        (NETHERLANDS, 'unknown', [seg('a', 10.0, 14.5)], True),  # one clear statement
        (NETHERLANDS, 'unknown', [seg('a', 10.0, 11.0), seg('b', 40.0, 41.5)], True),  # said twice
        (NETHERLANDS, 'unknown', [seg('a', None, None)], True),  # no readable timing: unchanged
        (NETHERLANDS, 'unknown', None, True),  # imported text has no transcript quotes
        ('David prefers window seats on long flights.', 'unknown', [seg('a', 0.0, 1.0)], True),  # not identity
        ('Coral lives in Brooklyn.', 'unknown', [seg('a', 0.0, 1.0)], True),  # not about the owner
        ('David joined the company about five months ago.', 'unknown', [seg('a', 0.0, 2.0)], False),
        ('He is 34 years old.', 'user', [seg('a', 0.0, 1.5)], False),  # resolved to the owner
        ('The User moved to Lisbon last year.', 'unknown', [seg('a', 0.0, 1.5)], False),
    ],
)
def test_owner_identity_facts_need_two_segments_or_one_clear_statement(monkeypatch, content, subject, segments, kept):
    memory = {'content': content, 'capture_context': {'attribution': 'unknown'}}
    assert gate(monkeypatch).drop(memory, subject, user_name='David', evidence_segments=segments) is not kept


def test_an_unknown_owner_name_never_matches_every_memory(monkeypatch):
    # "the user" stands in for a missing profile name; its words must not make every spec "about a person".
    assert gate(monkeypatch).drop(owner_said(GAME_SPECS[0]), 'third_party', user_name='the user')
    fragment = [seg('a', 0.0, 1.0)]
    assert not gate(monkeypatch).drop(
        owner_said('The office is based in Austin.'), 'unknown', user_name='the user', evidence_segments=fragment
    )


def test_source_guard_switch_off_keeps_specs_and_short_identity_facts(monkeypatch):
    monkeypatch.setenv(MEMORY_SOURCE_GUARD_ENV, 'off')
    g = gate(monkeypatch)
    assert not g.drop(owner_said(GAME_SPECS[0]), 'user', user_name='David')
    assert not g.drop(owner_said(NETHERLANDS), 'user', user_name='David', evidence_segments=[seg('a', 0.0, 2.0)])


# --- claim dedupe -----------------------------------------------------------------------------------------------


def test_instagram_restated_on_another_card_is_stored_once(monkeypatch):
    before = dropped('claim_duplicate')
    assert gate(monkeypatch, [INSTAGRAM_FIRST]).drop(owner_said(INSTAGRAM_AGAIN), 'unknown')
    assert dropped('claim_duplicate') == before + 1
    # A shorter restatement of a richer stored claim adds nothing either.
    assert gate(monkeypatch, ['David uses Cursor daily.']).drop(owner_said('David uses Cursor.'), 'unknown')


def test_a_tenure_that_changes_only_the_number_is_a_conflict_not_a_new_memory(monkeypatch):
    before = dropped('claim_conflict')
    assert gate(monkeypatch, [TENURE_FIVE]).drop({'content': TENURE_SIX}, 'unknown')
    assert dropped('claim_conflict') == before + 1


def test_restatements_within_one_batch_are_stored_once(monkeypatch):
    g = gate(monkeypatch)
    assert not g.drop(owner_said(INSTAGRAM_FIRST), 'unknown')
    assert g.drop(owner_said(INSTAGRAM_AGAIN), 'unknown')


@pytest.mark.parametrize(
    ('existing', 'new'),
    [
        ('David uses Instagram every day.', INSTAGRAM_FIRST),  # opposite claim, not a restatement
        ('David lives in Seattle.', NETHERLANDS),  # a different value is not a duplicate
        ('David likes coffee.', 'David likes coffee with oat milk and honey.'),  # adds detail
        ('David joined the Omi team five months ago.', 'David joined the Omi hardware team five months ago.'),
        ('David joined the gym two months ago.', 'David joined the company five months ago.'),
        (TENURE_FIVE, 'David joined his current early-stage startup team five months ago.'),
        ('David has two kids.', 'David has three kids.'),  # too short to compare
    ],
)
def test_distinct_claims_are_kept(monkeypatch, existing, new):
    assert not gate(monkeypatch, [existing]).drop(owner_said(new), 'unknown')


def test_claims_compare_only_within_one_subject(monkeypatch):
    rows = [{'content': INSTAGRAM_FIRST, 'conversation_id': 'older', 'subject_entity_id': 'person:coral'}]
    monkeypatch.setattr(quality_levers.memories_db, 'get_non_filtered_memories', lambda uid, **kw: rows)
    assert not quality_levers.MemoryGate('synthetic', 'current', None).drop(owner_said(INSTAGRAM_AGAIN), 'unknown')


def test_a_structured_memory_is_never_claim_deduped(monkeypatch):
    structured = {**owner_said(TENURE_SIX), 'predicate': 'joined_company', 'arguments': {'months_ago': 6}}
    assert not gate(monkeypatch, [TENURE_FIVE]).drop(structured, 'unknown')


def test_claim_dedupe_switch_off_keeps_restatements(monkeypatch):
    monkeypatch.setenv(MEMORY_CLAIM_DEDUPE_ENV, 'false')
    assert not gate(monkeypatch, [INSTAGRAM_FIRST]).drop(owner_said(INSTAGRAM_AGAIN), 'unknown')
    assert not gate(monkeypatch, [TENURE_FIVE]).drop({'content': TENURE_SIX}, 'unknown')


# --- canonical extraction wiring --------------------------------------------------------------------------------


@pytest.mark.parametrize(('seconds', 'stored'), [(2.0, 0), (4.5, 1)])
def test_canonical_extraction_hands_the_gate_each_candidates_quoted_segments(monkeypatch, pc, seconds, stored):
    monkeypatch.setenv('CONVERSATION_LLM_INPUT_DEDUPE_ENABLED', 'false')
    quote = "I'm living in the Netherlands so I don't"
    segments = [
        TranscriptSegment(
            id='owner',
            text=quote,
            speaker='SPEAKER_00',
            speaker_id=0,
            is_user=True,
            start=564.7,
            end=564.7 + seconds,
            speaker_match_source='conversation_voice',
        ),
        TranscriptSegment(
            id='other',
            text='So okay, so just having a wife.',
            speaker='SPEAKER_01',
            speaker_id=1,
            is_user=False,
            start=570.0,
            end=572.0,
        ),
    ]
    conversation = Conversation(
        structured={'title': 'Agent dictation', 'overview': '', 'category': 'personal'},
        id='6cde4b6c',
        created_at=datetime(2026, 12, 9, 16, tzinfo=timezone.utc),
        started_at=datetime(2026, 12, 9, 16, tzinfo=timezone.utc),
        finished_at=datetime(2026, 12, 9, 16, 30, tzinfo=timezone.utc),
        source='omi',
        transcript_segments=segments,
    )
    service = MagicMock()
    monkeypatch.setattr(pc, 'MemoryService', lambda **_kwargs: service)
    monkeypatch.setattr(pc, 'get_user_name', lambda *_args, **_kwargs: 'David')
    monkeypatch.setattr(transcript_for_llm, 'get_user_name', lambda *_args, **_kwargs: 'David')
    monkeypatch.setattr(pc, '_stored_meeting_context', lambda _conversation: None)
    monkeypatch.setattr(pc, 'build_conversation_prompt_prefix', lambda **kwargs: object())
    monkeypatch.setattr(pc.quality_levers.memories_db, 'get_non_filtered_memories', lambda uid, **kw: [])
    monkeypatch.setattr(
        pc,
        'extract_canonical_l1_memory_candidates',
        lambda *_args, **_kwargs: [
            SimpleNamespace(
                content=NETHERLANDS,
                about='user',
                speaker_label='SPEAKER_00',
                evidence_quotes=[quote],
                risk_flags=[],
                archive_class='general',
            )
        ],
    )
    result = pc._extract_memories_canonical('u', conversation, db_client=MagicMock())
    assert result.count == stored


@pytest.mark.parametrize('judgements', ['false', 'true'])
def test_imported_text_knows_the_owner_by_name(monkeypatch, pc, judgements):
    monkeypatch.setenv('MEMORY_L1_JUDGEMENTS_ENABLED', judgements)
    # Imported text names the owner as written; a prescription about the owner is a fact, not a spec.
    monkeypatch.setenv('CONVERSATION_LLM_INPUT_DEDUPE_ENABLED', 'false')
    from models.memories import Memory, MemoryCategory

    conversation = Conversation(
        structured={'title': 'Notes', 'overview': '', 'category': 'personal'},
        id='imported',
        created_at=datetime(2026, 12, 9, 16, tzinfo=timezone.utc),
        started_at=datetime(2026, 12, 9, 16, tzinfo=timezone.utc),
        finished_at=datetime(2026, 12, 9, 16, 30, tzinfo=timezone.utc),
        source='external_integration',
        external_data={'text': 'Reminder for David: renew the passport before March.', 'text_source': 'other'},
        transcript_segments=[],
    )
    service = MagicMock()
    monkeypatch.setattr(pc, 'MemoryService', lambda **_kwargs: service)
    monkeypatch.setattr(pc, 'get_user_name', lambda *_args, **_kwargs: 'David')
    monkeypatch.setattr(pc.quality_levers.memories_db, 'get_non_filtered_memories', lambda uid, **kw: [])
    monkeypatch.setattr(
        pc,
        'extract_memories_from_text',
        lambda *_args, **_kwargs: [
            Memory(content='David should renew his passport before March.', category=MemoryCategory.system),
            Memory(content='The game should let gates replace walls.', category=MemoryCategory.interesting),
        ],
    )
    result = pc._extract_memories_canonical('u', conversation, db_client=MagicMock())
    assert result.count == 1


@pytest.mark.parametrize('days,backfill', [(190, True), (1, False)])
def test_backfilled_conversation_memory_keeps_its_source_time_and_link(pc, days, backfill):
    from models.memories import Memory, MemoryDB

    said_at = datetime.now(timezone.utc) - timedelta(days=days)
    memory = MemoryDB.from_memory(
        Memory(content='The owner is building a memory system.'),
        'u',
        'old-card',
        False,
        source_id='old-card',
        source_type='conversation',
        source_captured_at=said_at,
    )
    payload = pc._canonical_conversation_write_payload(
        memory, source_id='old-card', evidence_quotes=[], subject_kind='user', sensitivity_labels=[], segments=[]
    )
    write, _ = canonical_memory_adapter._canonical_extraction_apply_write(
        'u',
        payload,
        control=MemoryControlState(uid='u', head_commit_id='c0', account_generation=1, source_generation=1),
    )
    patch = DurableMemoryPatch(**write.patch_payload)
    assert patch.valid_from == (said_at if backfill else None)
    item = _materialize_memory_item(
        uid='u', patch=patch, evidence=write.evidence, commit_id='c1', sequence=1, account_generation=1
    )
    row = canonical_memory_adapter.memory_item_to_memorydb(item)
    assert row.conversation_id == 'old-card'
    assert row.valid_at == (said_at if backfill else item.captured_at)
    # Storage time is unchanged: list order and the 48-hour short-term clock both read it.
    assert datetime.now(timezone.utc) - row.created_at < timedelta(minutes=1)
    assert item.expires_at > datetime.now(timezone.utc)
