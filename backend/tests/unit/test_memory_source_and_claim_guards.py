"""Memory source guard and claim dedupe: only corroborated facts about a person, each stored once.

All memory contents, names, places, transcript lines, IDs and timestamps below are invented. They keep the shapes the
guards cover: dictated game specs, a residence claim heard once in a garbled 2-second segment, a claim restated
at more length and a tenure that differs only in its number.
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
    "The puzzle should let mirrors be hung on top of doors and return the door's key.",
    'Water flow needs more interesting rules for limiting how streams split.',
    'Ferry routing should feel more natural and less tied to visible buoys or jetties.',
    'The puzzle should make lanterns burn oil as well as give light, so players must ration it.',
]
RESIDENCE = 'Marta lives in Portugal.'
GARBLED_QUOTE = "Was I'm living in Portugal but the we"
PINTEREST_FIRST = 'Marta says she does not use Pinterest.'
PINTEREST_AGAIN = (
    'Marta does not use Pinterest and said she will not sign up for it, mostly because she finds that endless '
    'picture feeds swallow her whole evenings.'
)
TENURE_FOUR = (
    'Marta said she joined the studio about four months ago; the studio had been around for about three years, '
    'and she described the small crew as five people who consider themselves early members.'
)
TENURE_SEVEN = (
    'Marta joined the studio about seven months ago; the studio had been operating for about three years, '
    'and she did not start it.'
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
        created_at=datetime(2026, 3, 4, tzinfo=timezone.utc),
        started_at=datetime(2026, 3, 4, tzinfo=timezone.utc),
        finished_at=datetime(2026, 3, 4, 0, 5, tzinfo=timezone.utc),
        source='omi',
        structured={'title': 'Puzzle game feedback'},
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
    # Even when bound to the owner's voice, owner speech alone does not make a spec a fact.
    assert gate(monkeypatch).drop(owner_said(content), 'third_party', user_name='Marta')
    assert dropped('spec') == before + 1


@pytest.mark.parametrize(
    'content',
    [
        'Marta should renew her library card before June.',
        'The User should avoid shellfish.',
        'He must water his seedlings every morning.',
        'Our crew should finish the set on Tuesday.',
        'The puzzle is set inside an old lighthouse.',  # no prescription
    ],
)
def test_a_prescription_about_a_person_or_a_plain_fact_is_kept(monkeypatch, content):
    assert not gate(monkeypatch).drop(owner_said(content), 'user', user_name='Marta Quill')


# --- identity corroboration -------------------------------------------------------------------------------------


def test_one_two_second_segment_cannot_make_a_residence_fact(monkeypatch):
    before = dropped('uncorroborated_identity')
    fragment = [seg('frag', 120.0, 122.0, GARBLED_QUOTE)]
    assert gate(monkeypatch).drop(owner_said(RESIDENCE), 'unknown', user_name='Marta', evidence_segments=fragment)
    assert dropped('uncorroborated_identity') == before + 1


@pytest.mark.parametrize(
    ('content', 'subject', 'segments', 'kept'),
    [
        (RESIDENCE, 'unknown', [seg('a', 10.0, 14.5)], True),  # one clear statement
        (RESIDENCE, 'unknown', [seg('a', 10.0, 11.0), seg('b', 40.0, 41.5)], True),  # said twice
        (RESIDENCE, 'unknown', [seg('a', None, None)], True),  # no readable timing: unchanged
        (RESIDENCE, 'unknown', None, True),  # imported text has no transcript quotes
        ('Marta prefers aisle seats on long flights.', 'unknown', [seg('a', 0.0, 1.0)], True),  # not identity
        ('Priya lives in Denver.', 'unknown', [seg('a', 0.0, 1.0)], True),  # not about the owner
        ('Marta joined the studio about four months ago.', 'unknown', [seg('a', 0.0, 2.0)], False),
        ('He is 41 years old.', 'user', [seg('a', 0.0, 1.5)], False),  # resolved to the owner
        ('The User moved to Tallinn last year.', 'unknown', [seg('a', 0.0, 1.5)], False),
    ],
)
def test_owner_identity_facts_need_two_segments_or_one_clear_statement(monkeypatch, content, subject, segments, kept):
    memory = {'content': content, 'capture_context': {'attribution': 'unknown'}}
    assert gate(monkeypatch).drop(memory, subject, user_name='Marta', evidence_segments=segments) is not kept


def test_an_unknown_owner_name_never_matches_every_memory(monkeypatch):
    # "the user" stands in for a missing profile name; its words must not make every spec "about a person".
    assert gate(monkeypatch).drop(owner_said(GAME_SPECS[0]), 'third_party', user_name='the user')
    fragment = [seg('a', 0.0, 1.0)]
    assert not gate(monkeypatch).drop(
        owner_said('The office is based in Halifax.'), 'unknown', user_name='the user', evidence_segments=fragment
    )


def test_source_guard_switch_off_keeps_specs_and_short_identity_facts(monkeypatch):
    monkeypatch.setenv(MEMORY_SOURCE_GUARD_ENV, 'off')
    g = gate(monkeypatch)
    assert not g.drop(owner_said(GAME_SPECS[0]), 'user', user_name='Marta')
    assert not g.drop(owner_said(RESIDENCE), 'user', user_name='Marta', evidence_segments=[seg('a', 0.0, 2.0)])


# --- claim dedupe -----------------------------------------------------------------------------------------------


def test_pinterest_restated_on_another_card_is_stored_once(monkeypatch):
    before = dropped('claim_duplicate')
    assert gate(monkeypatch, [PINTEREST_FIRST]).drop(owner_said(PINTEREST_AGAIN), 'unknown')
    assert dropped('claim_duplicate') == before + 1
    # A shorter restatement of a richer stored claim adds nothing either.
    assert gate(monkeypatch, ['Marta uses Vim daily.']).drop(owner_said('Marta uses Vim.'), 'unknown')


def test_a_tenure_that_changes_only_the_number_is_a_conflict_not_a_new_memory(monkeypatch):
    before = dropped('claim_conflict')
    assert gate(monkeypatch, [TENURE_FOUR]).drop({'content': TENURE_SEVEN}, 'unknown')
    assert dropped('claim_conflict') == before + 1


def test_restatements_within_one_batch_are_stored_once(monkeypatch):
    g = gate(monkeypatch)
    assert not g.drop(owner_said(PINTEREST_FIRST), 'unknown')
    assert g.drop(owner_said(PINTEREST_AGAIN), 'unknown')


@pytest.mark.parametrize(
    ('existing', 'new'),
    [
        ('Marta uses Pinterest every day.', PINTEREST_FIRST),  # opposite claim, not a restatement
        ('Marta lives in Oslo.', RESIDENCE),  # a different value is not a duplicate
        ('Marta likes tea.', 'Marta likes tea with lemon and honey.'),  # adds detail
        ('Marta joined the Larkfield team five months ago.', 'Marta joined the Larkfield props team five months ago.'),
        ('Marta joined the gym two months ago.', 'Marta joined the studio four months ago.'),
        (TENURE_FOUR, 'Marta joined her current touring film crew four months ago.'),
        ('Marta has two cats.', 'Marta has three cats.'),  # too short to compare
    ],
)
def test_distinct_claims_are_kept(monkeypatch, existing, new):
    assert not gate(monkeypatch, [existing]).drop(owner_said(new), 'unknown')


def test_claims_compare_only_within_one_subject(monkeypatch):
    rows = [{'content': PINTEREST_FIRST, 'conversation_id': 'older', 'subject_entity_id': 'person:priya'}]
    monkeypatch.setattr(quality_levers.memories_db, 'get_non_filtered_memories', lambda uid, **kw: rows)
    assert not quality_levers.MemoryGate('synthetic', 'current', None).drop(owner_said(PINTEREST_AGAIN), 'unknown')


def test_a_structured_memory_is_never_claim_deduped(monkeypatch):
    structured = {**owner_said(TENURE_SEVEN), 'predicate': 'joined_company', 'arguments': {'months_ago': 6}}
    assert not gate(monkeypatch, [TENURE_FOUR]).drop(structured, 'unknown')


def test_claim_dedupe_switch_off_keeps_restatements(monkeypatch):
    monkeypatch.setenv(MEMORY_CLAIM_DEDUPE_ENV, 'false')
    assert not gate(monkeypatch, [PINTEREST_FIRST]).drop(owner_said(PINTEREST_AGAIN), 'unknown')
    assert not gate(monkeypatch, [TENURE_FOUR]).drop({'content': TENURE_SEVEN}, 'unknown')


# --- canonical extraction wiring --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ('seconds', 'judged', 'stored'), [(2.0, False, 0), (4.5, False, 1), (2.0, True, 0), (4.5, True, 1)]
)
def test_canonical_extraction_hands_the_gate_each_candidates_quoted_segments(monkeypatch, pc, seconds, judged, stored):
    monkeypatch.setenv('CONVERSATION_LLM_INPUT_DEDUPE_ENABLED', 'false')
    quote = GARBLED_QUOTE
    segments = [
        TranscriptSegment(
            id='owner',
            text=quote,
            speaker='SPEAKER_00',
            speaker_id=0,
            is_user=True,
            start=120.0,
            end=120.0 + seconds,
            speaker_match_source='conversation_voice',
        ),
        TranscriptSegment(
            id='other',
            text='Right, and then maybe a second bicycle.',
            speaker='SPEAKER_01',
            speaker_id=1,
            is_user=False,
            start=126.0,
            end=128.0,
        ),
    ]
    conversation = Conversation(
        structured={'title': 'Work notes', 'overview': '', 'category': 'personal'},
        id='invented-card',
        created_at=datetime(2026, 3, 4, 16, tzinfo=timezone.utc),
        started_at=datetime(2026, 3, 4, 16, tzinfo=timezone.utc),
        finished_at=datetime(2026, 3, 4, 16, 30, tzinfo=timezone.utc),
        source='omi',
        transcript_segments=segments,
    )
    assignment = pc.l1_trial.Assignment(1, judged)
    assign = MagicMock(return_value=assignment)
    saved = MagicMock()
    monkeypatch.setattr(pc.l1_trial, 'assign', assign)
    monkeypatch.setattr(pc.l1_trial, 'record_saves', saved)
    service = MagicMock()
    committed = ['committed'] if stored else []
    service.replace_conversation_memories.return_value = {'committed_memory_ids': committed}
    monkeypatch.setattr(pc, 'MemoryService', lambda **_kwargs: service)
    monkeypatch.setattr(pc, 'get_user_name', lambda *_args, **_kwargs: 'Marta')
    monkeypatch.setattr(transcript_for_llm, 'get_user_name', lambda *_args, **_kwargs: 'Marta')
    monkeypatch.setattr(pc, '_stored_meeting_context', lambda _conversation: None)
    monkeypatch.setattr(pc, 'build_conversation_prompt_prefix', lambda **kwargs: object())
    monkeypatch.setattr(pc.quality_levers.memories_db, 'get_non_filtered_memories', lambda uid, **kw: [])
    extract = MagicMock(
        return_value=[
            SimpleNamespace(
                content=RESIDENCE,
                support='asserted',
                about='user',
                speaker_label='SPEAKER_00',
                evidence_quotes=[quote],
                risk_flags=[],
                archive_class='general',
            )
        ],
    )
    monkeypatch.setattr(pc, 'extract_canonical_l1_memory_candidates', extract)
    result = pc._extract_memories_canonical('u', conversation, db_client=MagicMock())
    assert result.count == stored
    assign.assert_called_once_with('u')
    assert extract.call_args.kwargs['judged'] is judged
    saved.assert_called_once_with('u', assignment, committed)


@pytest.mark.parametrize('judgements', ['false', 'true'])
def test_imported_text_knows_the_owner_by_name(monkeypatch, pc, judgements):
    monkeypatch.setenv('MEMORY_L1_JUDGEMENTS_ENABLED', judgements)
    # Imported text names the owner as written; a prescription about the owner is a fact, not a spec.
    monkeypatch.setenv('CONVERSATION_LLM_INPUT_DEDUPE_ENABLED', 'false')
    from models.memories import Memory, MemoryCategory

    conversation = Conversation(
        structured={'title': 'Notes', 'overview': '', 'category': 'personal'},
        id='imported',
        created_at=datetime(2026, 3, 4, 16, tzinfo=timezone.utc),
        started_at=datetime(2026, 3, 4, 16, tzinfo=timezone.utc),
        finished_at=datetime(2026, 3, 4, 16, 30, tzinfo=timezone.utc),
        source='external_integration',
        external_data={'text': 'Reminder for Marta: renew the library card before June.', 'text_source': 'other'},
        transcript_segments=[],
    )
    service = MagicMock()
    monkeypatch.setattr(pc, 'MemoryService', lambda **_kwargs: service)
    monkeypatch.setattr(pc, 'get_user_name', lambda *_args, **_kwargs: 'Marta')
    monkeypatch.setattr(pc.quality_levers.memories_db, 'get_non_filtered_memories', lambda uid, **kw: [])
    monkeypatch.setattr(
        pc,
        'extract_memories_from_text',
        lambda *_args, **_kwargs: [
            Memory(content='Marta should renew her library card before June.', category=MemoryCategory.system),
            Memory(content='The puzzle should let mirrors replace doors.', category=MemoryCategory.interesting),
        ],
    )
    result = pc._extract_memories_canonical('u', conversation, db_client=MagicMock())
    assert result.count == 1


@pytest.mark.parametrize('days,backfill', [(190, True), (1, False)])
def test_backfilled_conversation_memory_keeps_its_source_time_and_link(pc, days, backfill):
    from models.memories import Memory, MemoryDB

    said_at = datetime.now(timezone.utc) - timedelta(days=days)
    memory = MemoryDB.from_memory(
        Memory(content='The owner is building a garden shed.'),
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
