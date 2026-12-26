"""Surgical v3 quality and admitted-only daily synthesis: every kill switch on (default) and off.

Synthetic fixtures only: no real transcripts, titles, names, uids or conversation ids.
"""

import inspect
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from google.cloud.firestore_v1 import _helpers

from database import conversations as conversations_db
import database.notifications as notification_db
from config import conversations_v3 as v3_config
from config.memory_l1_admission import COMPOSER_REUSE_ENV
from models.conversation import Conversation, ConversationSpeakers
from models.conversation_photo import ConversationPhoto
from models.structured import ActionItem, Structured
from models.daily_summary import DailySummaryResponse
from models.transcript_segment import TranscriptSegment
from tests.unit.test_conversations_v3_native_manual_planner import entry, group, line, recording
from utils import prompts as prompt_templates
from utils.conversations import admission, l1_admission, media_consumers, relevance_content
from utils.conversations.processing_trigger import ProcessingTrigger
from utils.conversations.v3 import capture_timezone, daily_synthesis, outline, planner, policy, pre_filter
from utils.conversations.v3.summary import summary_eligible
from utils.llm import memories
from utils.stt import transcript_admission

SWITCHES = (
    v3_config.SURGICAL_COHESION_ENV,
    v3_config.SETTLE_OLDER_DEFAULT_ENV,
    v3_config.R20261026_02_GATE_ENV,
    v3_config.QUALITY_GUARDS_ENV,
    v3_config.DAILY_SYNTHESIS_ENV,
)
START = datetime(2026, 1, 5, 9, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def default_switches(monkeypatch):
    for name in (*SWITCHES, v3_config.SETTLE_OLDER_OWNERS_ENV, relevance_content.FLAG):
        monkeypatch.delenv(name, raising=False)


def off(monkeypatch, name):
    monkeypatch.setenv(name, 'off')


def segment(text, *, is_user=False, status=None, sid='s1'):
    row = {'id': sid, 'text': text, 'start': 0.0, 'end': 1.0, 'is_user': is_user}
    return {**row, 'speaker_identity_status': status} if status else row


def card(**fields):
    return {'id': 'synthetic-card', 'transcript_segments': [segment('synthetic words here', is_user=True)], **fields}


# --- switches ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize('name', SWITCHES)
def test_every_switch_defaults_on_and_turns_off(monkeypatch, name):
    reader = {
        v3_config.SURGICAL_COHESION_ENV: v3_config.surgical_cohesion_enabled,
        v3_config.R20261026_02_GATE_ENV: v3_config.r20261026_02_gate_enabled,
        v3_config.QUALITY_GUARDS_ENV: v3_config.quality_guards_enabled,
        v3_config.DAILY_SYNTHESIS_ENV: v3_config.daily_synthesis_enabled,
        v3_config.SETTLE_OLDER_DEFAULT_ENV: lambda: v3_config.settle_older_owner('synthetic-uid'),
    }[name]
    assert reader() is True
    for word in ('0', 'false', 'off'):
        monkeypatch.setenv(name, word)
        assert reader() is False


def test_settle_older_off_keeps_the_allowlist(monkeypatch):
    off(monkeypatch, v3_config.SETTLE_OLDER_DEFAULT_ENV)
    monkeypatch.setenv(v3_config.SETTLE_OLDER_OWNERS_ENV, '*')
    assert v3_config.settle_older_owner('synthetic-uid') is True
    assert v3_config.settle_older_owner('') is False


# --- R-20261026-02 gate ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    'fields',
    [
        {'home_hidden': True},
        {'kind': 'media'},
        {'kind': 'background'},
        {'kind': 'bystander'},
        {'kind': 'noise'},
        {'content_kind': 'media'},
        {'content_kind': 'noise'},
    ],
)
def test_gate_excludes_hidden_and_passive_cards_from_every_consumer(monkeypatch, fields):
    row = card(**fields)
    assert admission.excluded_by_r20261026_02(row)
    assert not admission.admit_to_life_graph(row)
    for consumer in ('memories', 'action_items', 'daily_summary', 'recap'):
        assert relevance_content.exclude_from_derived('synthetic-uid', row, consumer=consumer)
    # Notes still run: the card keeps its transcript and audio; nothing is discarded.
    assert not relevance_content.exclude_from_derived('synthetic-uid', row, consumer='notes')
    assert 'discarded' not in row
    off(monkeypatch, v3_config.R20261026_02_GATE_ENV)
    assert admission.admit_to_life_graph(row)
    assert not relevance_content.exclude_from_derived('synthetic-uid', row, consumer='memories')


@pytest.mark.parametrize(
    'authority', [{'user_title': 'Synthetic title'}, {'sync_relevance_user_kept': True}, {'has_photos': True}]
)
def test_user_authority_outranks_the_gate(authority):
    row = card(kind='media', home_hidden=True, **authority)
    assert admission.admit_to_life_graph(row)
    assert not relevance_content.exclude_from_derived('synthetic-uid', row, consumer='memories')
    bystander = card(transcript_segments=[segment('room talk one two three', status='not_user')], **authority)
    assert not admission.blocks_personal_extraction(bystander, 'memories')


def test_gate_admits_a_visible_conversation():
    row = card(kind='conversation', home_hidden=False, content_kind='conversation')
    assert admission.admit_to_life_graph(row)
    assert not relevance_content.exclude_from_derived('synthetic-uid', row, consumer='memories')


@pytest.mark.parametrize('hidden', [False, True])
def test_gate_reaches_l1_admission_and_summary_eligibility(monkeypatch, hidden):
    long_text = ' '.join(['word'] * 200)
    row = {
        'v3_derived': True,
        'home_hidden': hidden,
        'kind': 'conversation' if hidden else 'bystander',
        'transcript_segments': [segment(long_text, is_user=True)],
    }
    assert l1_admission.skip_reason(row) == l1_admission.NOISE
    assert summary_eligible(row) is False
    off(monkeypatch, v3_config.R20261026_02_GATE_ENV)
    assert l1_admission.skip_reason(row) is None
    # A hidden card cannot start a summary even with the life graph gate disabled.
    assert summary_eligible(row) is (not hidden)


@pytest.mark.parametrize('fields', [{'home_hidden': True}, {'kind': 'media'}, {'kind': 'background'}])
def test_l1_gate_holds_with_episode_composer_reuse_off(monkeypatch, fields):
    monkeypatch.setenv(COMPOSER_REUSE_ENV, 'false')
    row = {'kind': 'conversation', 'transcript_segments': [segment(' '.join(['word'] * 200), is_user=True)], **fields}
    assert l1_admission.skip_reason(row) == l1_admission.NOISE
    assert l1_admission.skip_reason({**row, 'starred': True}) is None  # a curated card still extracts
    assert l1_admission.skip_reason({**row, 'home_hidden': False, 'kind': 'conversation'}) is None
    off(monkeypatch, v3_config.R20261026_02_GATE_ENV)
    assert l1_admission.skip_reason(row) is None


def test_eligible_conversations_gate_holds_with_media_noise_mode_unset(monkeypatch):
    rows = [
        card(kind='media'),
        card(kind='background'),
        card(home_hidden=True),
        card(content_kind='noise'),
        card(kind='conversation', home_hidden=False),
    ]
    assert media_consumers.eligible_conversations('synthetic-uid', rows) == rows[-1:]
    off(monkeypatch, v3_config.R20261026_02_GATE_ENV)
    assert media_consumers.eligible_conversations('synthetic-uid', rows) == rows


# --- zero-owner guard -----------------------------------------------------------------------------------------------


def test_zero_owner_guard_blocks_only_a_conclusive_owner_absence(monkeypatch):
    bystander = card(transcript_segments=[segment('room talk one two three', status='not_user')])
    unknown = card(transcript_segments=[segment('room talk one two three', status='no_match')])
    implicit = card(transcript_segments=[segment('room talk one two three')])  # is_user False, no status (unenrolled)
    owner = card(transcript_segments=[segment('my own words', is_user=True)])
    assert admission.blocks_personal_extraction(bystander, 'memories')
    assert admission.blocks_personal_extraction(bystander, 'action_items')
    assert not admission.blocks_personal_extraction(implicit, 'memories')
    assert not admission.blocks_personal_extraction(implicit, 'action_items')
    assert not admission.blocks_personal_extraction(implicit, 'short_tasks')
    assert not admission.blocks_personal_extraction(unknown, 'memories')  # inconclusive: owner_words=unknown
    assert not admission.blocks_personal_extraction(owner, 'memories')
    assert not admission.blocks_personal_extraction(bystander, 'daily_summary')  # not a personal consumer
    assert relevance_content.exclude_from_derived('synthetic-uid', bystander, consumer='memories')
    assert not admission.blocks_personal_extraction({**bystander, 'source': 'external_integration'}, 'memories')
    off(monkeypatch, v3_config.QUALITY_GUARDS_ENV)
    assert not admission.blocks_personal_extraction(bystander, 'memories')


def test_trap_a_no_voiceprint_and_unknown_voices_keep_personal_extraction():
    row = card(
        transcript_segments=[segment('unknown speech', sid=sid, status='unknown') for sid in ('a', 'b')],
        speaker_resolution={'status': 'capture'},
    )
    assert not any(admission.blocks_personal_extraction(row, c) for c in admission.PERSONAL_CONSUMERS)


@pytest.mark.parametrize('as_model', [False, True])
def test_resolved_owner_comparison_blocks_personal_extraction_but_keeps_notes(monkeypatch, as_model):
    fields = {
        'transcript_segments': [segment('bystander speech', sid=sid, status='no_match') for sid in ('a', 'b')],
        'speaker_resolution': {'status': 'resolved', 'owner_profile_compared': True},
    }
    row = _processed(**fields) if as_model else card(**fields)
    for consumer in ('memories', 'action_items', 'short_tasks'):
        assert admission.blocks_personal_extraction(row, consumer)
    assert not admission.blocks_personal_extraction(row, 'notes')
    off(monkeypatch, v3_config.QUALITY_GUARDS_ENV)
    assert not admission.blocks_personal_extraction(row, 'memories')


@pytest.mark.parametrize(
    'resolution, statuses',
    [
        ({'status': 'resolved'}, ['no_match', 'no_match']),
        ({'status': 'resolved', 'owner_profile_compared': None}, ['no_match', 'no_match']),
        ({'status': 'resolved', 'owner_profile_compared': False}, ['no_match', 'no_match']),
        ({'status': 'unavailable', 'owner_profile_compared': True}, ['no_match', 'no_match']),
        ({'status': 'resolved', 'owner_profile_compared': True}, ['no_match', 'user']),
        ({'status': 'resolved', 'owner_profile_compared': True}, ['ambiguous', 'ambiguous']),
        ({'status': 'resolved', 'owner_profile_compared': True}, ['no_match', 'unknown']),
    ],
)
def test_no_match_requires_a_receipt_and_every_voice_must_decide(resolution, statuses):
    row = card(
        transcript_segments=[segment('synthetic speech', sid=str(i), status=s) for i, s in enumerate(statuses)],
        speaker_resolution=resolution,
    )
    assert not any(admission.blocks_personal_extraction(row, c) for c in admission.PERSONAL_CONSUMERS)


@pytest.mark.parametrize(
    'authority',
    [
        {'user_title': 'Synthetic title'},
        {'source': 'external_integration'},
        {'has_photos': True},
        {'sync_relevance_user_kept': True},
    ],
)
def test_user_authority_beats_a_resolved_owner_comparison(authority):
    row = card(
        transcript_segments=[segment('bystander speech', status='no_match')],
        speaker_resolution={'status': 'resolved', 'owner_profile_compared': True},
        **authority,
    )
    assert not admission.blocks_personal_extraction(row, 'action_items')


def test_manual_owner_label_beats_a_resolved_owner_comparison():
    row = card(
        transcript_segments=[
            segment('bystander speech', status='no_match'),
            {
                **segment('I am speaking here', sid='manual', is_user=True, status='no_match'),
                'end': 4.0,
                'speaker_label_source': 'manual',
            },
        ],
        speaker_resolution={'status': 'resolved', 'owner_profile_compared': True},
    )
    assert not admission.blocks_personal_extraction(row, 'action_items')


def test_manual_end_short_note_keeps_personal_extraction_despite_a_voiceprint_miss():
    # A 3 s manually finished voice note: one segment, owner compared, no_match (a short-clip false reject).
    fields = {
        'transcript_segments': [segment('remind me to call the exterminator tomorrow', status='no_match')],
        'speaker_resolution': {'status': 'resolved', 'owner_profile_compared': True},
    }
    note = card(manual_end=True, **fields)
    assert not any(admission.blocks_personal_extraction(note, c) for c in admission.PERSONAL_CONSUMERS)
    assert not relevance_content.exclude_from_derived('synthetic-uid', note, consumer='action_items')
    written = _processed(manual_end=True, **fields)
    admission.apply_at_write(written, ProcessingTrigger.CAPTURE_END, user_kept=False)
    assert [item.description for item in written.structured.action_items] == ['Send the draft']
    # The same card captured automatically is still a conclusive zero-owner card.
    automatic = card(manual_end=False, **fields)
    for consumer in admission.PERSONAL_CONSUMERS:
        assert admission.blocks_personal_extraction(automatic, consumer)


def test_manual_end_keeps_the_zero_owner_guard_on_a_long_or_labelled_capture():
    # A manual Finish over a meeting the owner never spoke in is still a conclusive zero-owner card.
    resolved = {'status': 'resolved', 'owner_profile_compared': True}
    meeting = [segment(' '.join(['word'] * 200), status='no_match')]
    other = [segment('remind me to call the exterminator', status='not_user')]
    two_voices = [segment('remind me to call', status='no_match'), segment('sure', status='no_match', sid='s2')]
    two_voices[1]['speaker'] = 'SPEAKER_01'
    for segments in (meeting, other, two_voices):
        row = card(manual_end=True, transcript_segments=segments, speaker_resolution=resolved)
        assert not admission.short_manual_self_note(row)
        for consumer in admission.PERSONAL_CONSUMERS:
            assert admission.blocks_personal_extraction(row, consumer)


@pytest.mark.parametrize(
    'passive', [{'kind': 'media'}, {'kind': 'background'}, {'content_kind': 'media'}, {'home_hidden': True}]
)
def test_manual_end_never_admits_a_passive_card(passive):
    # R-20261026-02 still holds for a manual Finish over media, background or a hidden card.
    row = card(manual_end=True, transcript_segments=[segment('broadcast words', status='not_user')], **passive)
    assert admission.excluded_by_r20261026_02(row)
    for consumer in (*admission.PERSONAL_CONSUMERS, 'daily_summary'):
        assert admission.blocks_personal_extraction(row, consumer)


@pytest.mark.parametrize('level', ['standard', 'enhanced'])
def test_owner_comparison_receipt_round_trips_through_firestore_codec(level):
    conversation = _processed(
        speaker_resolution={'status': 'resolved', 'owner_profile_compared': True},
        transcript_segments=[segment('bystander speech', status='no_match')],
    )
    assert 'owner_profile_compared' not in conversation.model_dump(mode='json')['speaker_resolution']
    for mode in ('validation', 'serialization'):
        assert 'owner_profile_compared' not in ConversationSpeakers.model_json_schema(mode=mode)['properties']

    for compared in (True, None):
        conversation.speaker_resolution.owner_profile_compared = compared
        payload = conversations_db.encode_conversation_for_write(
            'synthetic-uid', {**conversation.model_dump(), 'data_protection_level': level}, level
        )
        # Use the SDK's own Firestore Value encoding between the production write and read codecs.
        stored = _helpers.decode_dict(_helpers.encode_dict(payload), None)
        assert stored['speaker_resolution']['owner_profile_compared'] is compared
        readable = conversations_db.prepare_conversation_for_read(stored, 'synthetic-uid')
        restored = Conversation.model_validate(readable)
        assert restored.speaker_resolution.owner_profile_compared is compared
        assert admission.blocks_personal_extraction(restored, 'memories') is bool(compared)


def _processed(**fields):
    base = dict(
        id='synthetic-card',
        created_at=START,
        started_at=START,
        finished_at=START + timedelta(minutes=2),
        source='omi',
        structured=Structured(title='Synthetic planning', action_items=[ActionItem(description='Send the draft')]),
        transcript_segments=[TranscriptSegment(**segment(' '.join(['word'] * 80), is_user=True))],
    )
    base.update(fields)
    return Conversation(**base)


def test_write_strips_tasks_from_blocked_cards_and_keeps_admitted_ones():
    admitted = _processed()
    admission.apply_at_write(admitted, ProcessingTrigger.CAPTURE_END, user_kept=False)
    assert len(admitted.structured.action_items) == 1 and not admitted.home_hidden
    bystander = _processed(
        transcript_segments=[TranscriptSegment(**segment(' '.join(['talk'] * 80), status='not_user'))]
    )
    admission.apply_at_write(bystander, ProcessingTrigger.CAPTURE_END, user_kept=False)
    assert bystander.structured.action_items == []
    assert bystander.transcript_segments and not bystander.discarded


# --- write-time Home hide ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    'title,words,minutes,manual,expected',
    [
        ('Synthetic planning', 20, 12, False, admission.HOLLOW_REASON),
        ('Synthetic planning', 20, 12, True, None),
        ('Synthetic planning', 60, 12, False, None),
        ('Unclear room audio', 40, 2, False, admission.FRAGMENT_TITLE_REASON),
        ('Fragmentary speech', 40, 2, False, admission.FRAGMENT_TITLE_REASON),
        ('Brief Unclear exchange', 40, 2, False, admission.FRAGMENT_TITLE_REASON),
        ('Unintelligible audio', 40, 2, False, admission.FRAGMENT_TITLE_REASON),
        ('Background chatter', 40, 2, False, admission.FRAGMENT_TITLE_REASON),
        ('Nearby Room talk', 40, 2, False, admission.FRAGMENT_TITLE_REASON),
        ('Fragmentary Background Speech', 40, 2, False, admission.FRAGMENT_TITLE_REASON),
        ('Unclear Speech Fragments', 40, 2, False, admission.FRAGMENT_TITLE_REASON),
        ('Unclear', 40, 2, False, admission.FRAGMENT_TITLE_REASON),
        ('Background check timeline', 40, 2, False, None),
        ('Background music licensing', 40, 2, False, None),
        ('Unclear requirements for the launch', 40, 2, False, None),
        ('Nearby room booking', 40, 2, False, None),
        ('Unclear room audio', 60, 2, False, None),
        ('Unclear Japanese Fragment', 59, 2, False, admission.FRAGMENT_TITLE_REASON),
        ('Unclear Japanese Fragment', 60, 2, False, None),
        ('Specific conversation', 49, 10, False, admission.HOLLOW_REASON),
        ('Specific conversation', 50, 10, False, None),
        ('Unclear room audio', 40, 2, True, None),
        ('Synthetic planning', 40, 2, False, None),
    ],
)
def test_home_hide_reason(monkeypatch, title, words, minutes, manual, expected):
    assert admission.home_hide_reason(title=title, words=words, seconds=minutes * 60, manual_end=manual) == expected
    off(monkeypatch, v3_config.QUALITY_GUARDS_ENV)
    assert admission.home_hide_reason(title=title, words=words, seconds=minutes * 60, manual_end=manual) is None


def test_processed_write_hides_legacy_hollow_rows_on_automatic_triggers_only():
    def hollow(**fields):
        return _processed(
            finished_at=START + timedelta(minutes=15),
            transcript_segments=[TranscriptSegment(**segment('a few words only', is_user=True))],
            **fields,
        )

    row = hollow()
    admission.apply_at_write(row, ProcessingTrigger.CAPTURE_END, user_kept=False)
    assert row.home_hidden is True and row.home_hidden_reason == admission.HOLLOW_REASON
    assert row.structured.action_items == []  # a hidden card is out of the life graph
    for trigger, kept, fields in (
        (ProcessingTrigger.USER_REPROCESS, False, {}),
        (ProcessingTrigger.CAPTURE_END, True, {}),
        (ProcessingTrigger.CAPTURE_END, False, {'manual_end': True}),
        (ProcessingTrigger.CAPTURE_END, False, {'v3_derived': True}),  # the planner owns v3 visibility
    ):
        row = hollow(**fields)
        admission.apply_at_write(row, trigger, user_kept=kept)
        assert not row.home_hidden


def test_legacy_hollow_card_shows_again_once_an_append_brings_speech():
    row = _processed(
        finished_at=START + timedelta(minutes=15),
        transcript_segments=[TranscriptSegment(**segment('a few words only', is_user=True))],
    )
    admission.apply_at_write(row, ProcessingTrigger.CAPTURE_END, user_kept=False)
    assert row.home_hidden is True and row.home_hidden_reason == admission.HOLLOW_REASON
    # A later WAL append lands real speech; the next automatic write reprocesses the same card.
    row.transcript_segments.append(TranscriptSegment(**segment(' '.join(['word'] * 80), is_user=True, sid='s2')))
    admission.apply_at_write(row, ProcessingTrigger.SYNC_UPDATE, user_kept=False)
    assert row.home_hidden is False and row.home_hidden_reason is None
    # Another rule's hide is never cleared or relabelled by this one.
    other = _processed(home_hidden=True, home_hidden_reason='noise')
    admission.apply_at_write(other, ProcessingTrigger.SYNC_UPDATE, user_kept=False)
    assert other.home_hidden is True and other.home_hidden_reason == 'noise'


def _hollow(**fields):
    """A legacy card of at least ten minutes with fewer than fifty words."""
    return _processed(
        finished_at=START + timedelta(minutes=15),
        transcript_segments=[TranscriptSegment(**segment('a few words only', is_user=True))],
        **fields,
    )


USER_CURATION = (
    {'photos': [ConversationPhoto(base64='c3ludGhldGlj')]},
    {'user_title': 'Synthetic user title'},
    {'starred': True},
)
AUTOMATIC_TRIGGERS = (ProcessingTrigger.CAPTURE_END, ProcessingTrigger.CLIENT_FINALIZE, ProcessingTrigger.SYNC_UPDATE)


@pytest.mark.parametrize('trigger', AUTOMATIC_TRIGGERS)
@pytest.mark.parametrize('curation', USER_CURATION)
def test_user_curated_hollow_card_stays_on_home(trigger, curation):
    row = _hollow(**curation)
    assert admission.processed_home_hide(row) is None
    admission.apply_at_write(row, trigger, user_kept=False)
    assert row.home_hidden is not True and row.home_hidden_reason is None
    assert admission.processed_home_hide(_hollow()) == admission.HOLLOW_REASON  # the same card uncurated hides


@pytest.mark.parametrize('curation', USER_CURATION)
def test_owned_hide_clears_once_the_card_gains_user_curation(curation):
    row = _hollow()
    admission.apply_at_write(row, ProcessingTrigger.CAPTURE_END, user_kept=False)
    assert row.home_hidden is True and row.home_hidden_reason == admission.HOLLOW_REASON
    for name, value in curation.items():
        setattr(row, name, value)
    admission.apply_at_write(row, ProcessingTrigger.SYNC_UPDATE, user_kept=False)
    assert row.home_hidden is False and row.home_hidden_reason is None
    # Another rule's hide stays that rule's verdict, curated or not.
    other = _hollow(home_hidden=True, home_hidden_reason='noise', **curation)
    admission.apply_at_write(other, ProcessingTrigger.SYNC_UPDATE, user_kept=False)
    assert other.home_hidden is True and other.home_hidden_reason == 'noise'


# --- repeat collapse ---------------------------------------------------------------------------------------------------


def test_repeat_collapse_ascii_and_non_ascii_within_a_segment():
    text, removed = pre_filter.collapse_text('Thanks for watching today. ' * 4 + 'Something else here.')
    assert removed == 3 and text.count('Thanks for watching today') == 1 and 'Something else here' in text
    cjk, removed = pre_filter.collapse_text('这是合成的句子。' * 3)
    assert removed == 2 and cjk.count('这是合成的句子') == 1
    short, removed = pre_filter.collapse_text('Yes yes. Yes yes. Yes yes.')
    assert removed == 0 and short == 'Yes yes. Yes yes. Yes yes.'


def test_repeat_collapse_across_segments_never_touches_owner_speech():
    loop = [segment('please subscribe to the channel', sid=f'n{i}') for i in range(4)]
    kept, removed = pre_filter.collapse_segments(loop)
    assert [s['id'] for s in kept] == ['n0'] and removed == 3
    owner = [segment('please subscribe to the channel', is_user=True, sid=f'o{i}') for i in range(4)]
    assert pre_filter.collapse_segments(owner) == (owner, 0)
    looped_owner = [segment('I said this. ' * 4, is_user=True)]
    assert pre_filter.collapse_segments(looped_owner)[0] == looped_owner
    identified = [segment('please subscribe to the channel', status='user', sid=f'u{i}') for i in range(3)]
    assert pre_filter.collapse_segments(identified) == (identified, 0)


def test_stt_admission_never_drops_unresolved_ascii_loops(monkeypatch):
    # Sync sets is_user False on every word before diarization: an unresolved segment may be the owner speaking.
    monkeypatch.setenv(relevance_content.FLAG, 'off')
    unresolved = segment('Thanks for watching today. Thanks for watching today. Thanks for watching today.')
    assert transcript_admission.hallucination_rule(unresolved) is None
    assert transcript_admission.filter_admission('', [unresolved], origin='sync') == ([unresolved], [])
    unknown = TranscriptSegment(**unresolved)  # the model's default identity status is unknown
    assert transcript_admission.admit_segments('', [unknown], origin='sync') == [unknown]
    run = [segment('Thanks for watching today.', sid=f'r{i}') for i in range(4)]
    for index, row in enumerate(run):
        row.update(start=float(index), end=float(index) + 1.0)
    assert transcript_admission.admit_segments('', run, origin='sync') == run
    not_owner = [{**row, 'speaker_identity_status': 'not_user'} for row in run]
    assert len(transcript_admission.admit_segments('', not_owner, origin='sync')) < len(not_owner)
    # The v3 card's post-diarization collapse still keeps one copy of a non-owner loop.
    assert [s['id'] for s in pre_filter.collapse_segments(not_owner)[0]] == ['r0']


def test_stt_admission_drops_ascii_loops_on_non_owner_speech(monkeypatch):
    monkeypatch.setenv(relevance_content.FLAG, 'off')
    looped = segment(
        'Thanks for watching today. Thanks for watching today. Thanks for watching today.', status='not_user'
    )
    assert transcript_admission.hallucination_rule(looped) == 'repeated_sentence'
    admitted, receipts = transcript_admission.filter_admission('', [looped], origin='live')
    assert admitted == [] and receipts[0].dropped
    owner = {**looped, 'is_user': True}
    assert transcript_admission.admit_segments('', [owner], origin='live') == [owner]
    silence = segment('[silence]')
    assert transcript_admission.admit_segments('', [silence], origin='live') == [silence]  # media-noise mode owns it
    off(monkeypatch, v3_config.QUALITY_GUARDS_ENV)
    assert transcript_admission.hallucination_rule(looped) is None
    assert transcript_admission.filter_admission('', [looped], origin='live') == ([looped], [])


# --- outline cohesion and capture timezone ------------------------------------------------------------------------


def _group():
    line = {
        'start': START,
        'end': START + timedelta(seconds=5),
        'text': 'synthetic words here',
        'speaker': 'Speaker',
        'conversation_id': 'synthetic-recording',
        'segment': segment('synthetic words here'),
    }
    return {'lines': [line], 'end': line['end']}


def test_outline_prompt_keeps_one_stretch_as_one_conversation(monkeypatch):
    prompt = outline.messages(_group(), timezone.utc)[0][1]
    assert outline.STRETCH_RULE in prompt and outline.PASSIVE_RULE in prompt
    assert outline.CHANGE_STARTS_CONVERSATION not in prompt
    cached = outline.messages(_group(), timezone.utc, cache_prefix=True)
    assert cached[0] == ('system', outline.outline_cache_prefix()) and outline.COHESION_OVERRIDE in cached[1][1]
    off(monkeypatch, v3_config.SURGICAL_COHESION_ENV)
    legacy = outline.messages(_group(), timezone.utc)[0][1]
    assert outline.CHANGE_STARTS_CONVERSATION in legacy and outline.STRETCH_RULE not in legacy
    assert outline.COHESION_OVERRIDE not in outline.messages(_group(), timezone.utc, cache_prefix=True)[1][1]


def test_outline_renders_the_capture_timezone(monkeypatch):
    monkeypatch.setattr(notification_db, 'get_cached_user_time_zone', lambda uid: 'Asia/Tokyo')
    tz = capture_timezone.capture_timezone('synthetic-uid')
    assert tz == ZoneInfo('Asia/Tokyo')
    assert '[L1 18:00]' in outline.messages(_group(), tz)[1][1]
    monkeypatch.setattr(notification_db, 'get_cached_user_time_zone', lambda uid: None)
    assert capture_timezone.capture_timezone('synthetic-uid') == timezone.utc
    monkeypatch.setattr(notification_db, 'get_cached_user_time_zone', lambda uid: 'Not/AZone')
    assert capture_timezone.capture_timezone('synthetic-uid') == timezone.utc
    monkeypatch.setattr(notification_db, 'get_cached_user_time_zone', lambda uid: 'Asia/Tokyo')
    off(monkeypatch, v3_config.SURGICAL_COHESION_ENV)
    assert capture_timezone.capture_timezone('synthetic-uid') == timezone.utc


def test_capture_timezone_degradation_is_counted_as_a_fallback(monkeypatch):
    calls = []
    monkeypatch.setattr(capture_timezone, 'record_fallback', lambda **kwargs: calls.append(kwargs))

    def unavailable(uid):
        raise RuntimeError('synthetic read failure')

    for reader in (unavailable, lambda uid: 'Not/AZone', lambda uid: '../escape'):
        monkeypatch.setattr(notification_db, 'get_cached_user_time_zone', reader)
        assert capture_timezone.capture_timezone('synthetic-uid') == timezone.utc
    assert [(c['component'], c['from_mode'], c['to_mode'], c['reason'], c['outcome']) for c in calls] == [
        ('other', 'capture_timezone', 'utc', 'unavailable', 'degraded'),
        ('other', 'capture_timezone', 'utc', 'malformed', 'degraded'),
        ('other', 'capture_timezone', 'utc', 'malformed', 'degraded'),
    ]
    calls.clear()
    for name in (None, 'Asia/Tokyo'):  # no stored zone is the expected UTC path, not a fallback
        monkeypatch.setattr(notification_db, 'get_cached_user_time_zone', lambda uid, name=name: name)
        capture_timezone.capture_timezone('synthetic-uid')
    assert calls == []


def test_sitdown_join_crosses_people_inside_one_stretch(monkeypatch):
    lines = [{'text': ' '.join(['word'] * 40)} for _ in range(4)]
    entries = [
        {'first_line': 1, 'kind': 'conversation', 'title': 'A', 'line': '', 'people': ['Alpha'], 'sections': []},
        {'first_line': 3, 'kind': 'conversation', 'title': 'B', 'line': '', 'people': ['Beta'], 'sections': []},
    ]
    assert len(planner._join_sitdown(lines, entries)) == 1  # pyright: ignore[reportPrivateUsage]
    off(monkeypatch, v3_config.SURGICAL_COHESION_ENV)
    assert len(planner._join_sitdown(lines, entries)) == 2  # pyright: ignore[reportPrivateUsage]


# --- memory prompt ---------------------------------------------------------------------------------------------------


def test_memory_prompt_drops_the_unclear_attribution_fallback(monkeypatch):
    guarded = memories._extract_memories_prompt()  # pyright: ignore[reportPrivateUsage]
    text = guarded.messages[0].prompt.template
    assert 'use natural phrasing like "{user_name} discussed' not in text
    assert 'OMIT the memory' in text and 'jokes, banter' in text
    assert set(guarded.input_variables) == set(prompt_templates.extract_memories_prompt.input_variables)
    off(monkeypatch, v3_config.QUALITY_GUARDS_ENV)
    assert memories._extract_memories_prompt() is prompt_templates.extract_memories_prompt  # pyright: ignore


# --- daily synthesis ---------------------------------------------------------------------------------------------------


def _episode(number, *, minutes, **fields):
    return SimpleNamespace(
        id=f'synthetic-{number}',
        started_at=START + timedelta(minutes=minutes),
        discarded=False,
        home_hidden=fields.pop('home_hidden', False),
        kind=fields.pop('kind', 'conversation'),
        content_kind=fields.pop('content_kind', None),
        structured=SimpleNamespace(
            title=f'Synthetic topic {number}',
            overview='A synthetic overview.',
            action_items=[SimpleNamespace(description='Synthetic follow-up')],
        ),
    )


REPLY = {
    'headline': 'A synthetic day of planning and follow-ups across two threads',
    'day_narrative': 'Morning planning led into an afternoon review.',
    'key_decisions_and_facts': ['Chose the synthetic plan', 'Chose the synthetic plan'],
    'open_action_items': ['Synthetic follow-up'],
    'voice_work_summary': 'Dictated two synthetic notes.',
    'episodes': [
        {'id': '1', 'local_time': '09:00', 'title': 'Synthetic topic 1', 'one_liner': 'Planned it.'},
        {'id': '2', 'local_time': '11:00', 'title': 'Synthetic topic 2', 'one_liner': 'Reviewed it.'},
        {'id': '9', 'local_time': '12:00', 'title': 'Invented', 'one_liner': 'Not a real episode.'},
    ],
}


def _day():
    return [
        _episode(2, minutes=120),
        _episode(1, minutes=0),
        _episode(3, minutes=30, home_hidden=True),
        _episode(4, minutes=40, kind='media'),
        _episode(5, minutes=50, content_kind='noise'),
        _episode(6, minutes=60 * 30),  # clock-skewed far outside the window
        _episode(7, minutes=90, kind='voice_work'),
    ]


def test_synthesis_reads_only_admitted_episodes_and_validates_against_the_response_model():
    prompts = []

    def invoke(prompt):
        prompts.append(prompt)
        return '```json\n' + json.dumps(REPLY) + '\n```'

    end = START + timedelta(hours=12)
    fields = daily_synthesis.summary_fields(
        'synthetic-uid',
        _day(),
        tz=timezone.utc,
        start=START,
        end=end,
        language_rule='OUTPUT LANGUAGE: en.',
        invoke=invoke,
    )
    assert len(prompts) == 1  # one call: no extra hop
    system, language, human = prompts[0]
    assert system == ('system', daily_synthesis.DAILY_SYNTHESIS_SYSTEM_PROMPT) and language[1].startswith('OUTPUT')
    body = json.loads(human[1])
    assert [row['title'] for row in body['episodes']] == ['Synthetic topic 1', 'Synthetic topic 2']
    assert body['voice_work_titles'] == [{'local_time': '10:30', 'title': 'Synthetic topic 7'}]
    assert 'synthetic-' not in human[1]  # positional ids only
    assert fields['headline'] == REPLY['headline']
    assert fields['overview'].endswith('Dictated two synthetic notes.')
    # The invented episode 9 names nothing that happened: it is omitted, never shown as an unlinked highlight.
    assert [h['conversation_ids'] for h in fields['highlights']] == [['synthetic-1'], ['synthetic-2']]
    assert 'Invented' not in json.dumps(fields)
    assert [d['decision'] for d in fields['decisions_made']] == ['Chose the synthetic plan']
    record = {'id': 'x', 'date': '2026-01-05', 'created_at': START.isoformat(), **fields}
    assert DailySummaryResponse.model_validate(record).headline == REPLY['headline']


@pytest.mark.parametrize('reply', ['not json', json.dumps({'headline': ''}), json.dumps(['list'])])
def test_synthesis_falls_back_to_legacy_on_an_unusable_reply(reply):
    end = START + timedelta(hours=12)
    assert (
        daily_synthesis.summary_fields('u', _day(), tz=timezone.utc, start=START, end=end, invoke=lambda p: reply)
        is None
    )


@pytest.mark.parametrize('error', [TimeoutError('synthetic'), RuntimeError('synthetic 503'), ConnectionError()])
def test_synthesis_falls_back_to_legacy_on_a_provider_error(error, caplog):
    def invoke(prompt):
        raise error

    end = START + timedelta(hours=12)
    assert daily_synthesis.summary_fields('u', _day(), tz=timezone.utc, start=START, end=end, invoke=invoke) is None
    assert f'exception_type={type(error).__name__}' in caplog.text and 'synthetic' not in caplog.text


def test_synthesis_keeps_the_newest_episodes_in_time_order():
    day = [_episode(number, minutes=number) for number in range(85, 0, -1)]
    end = START + timedelta(hours=12)
    episodes, _ = daily_synthesis.select(day, START, end)
    assert len(episodes) == daily_synthesis.MAX_EPISODES == 80
    assert [row.id for row in episodes] == [f'synthetic-{number}' for number in range(6, 86)]


def test_synthesis_off_or_nothing_admitted_uses_legacy(monkeypatch):
    end = START + timedelta(hours=12)
    calls = []
    invoke = lambda prompt: calls.append(prompt) or json.dumps(REPLY)
    hidden = [_episode(1, minutes=0, home_hidden=True)]
    assert daily_synthesis.summary_fields('u', hidden, tz=timezone.utc, start=START, end=end, invoke=invoke) is None
    off(monkeypatch, v3_config.DAILY_SYNTHESIS_ENV)
    assert daily_synthesis.summary_fields('u', _day(), tz=timezone.utc, start=START, end=end, invoke=invoke) is None
    assert calls == []


def test_synthesis_meters_its_call_as_the_daily_summary_feature():
    source = inspect.getsource(daily_synthesis.default_invoke)
    assert 'track_usage(uid, Features.DAILY_SUMMARY)' in source and "get_llm('daily_summary'" in source


def test_synthesis_failure_is_counted_as_a_fallback(monkeypatch):
    calls = []
    monkeypatch.setattr(daily_synthesis, 'record_fallback', lambda **kwargs: calls.append(kwargs))
    end = START + timedelta(hours=12)

    def timeout(prompt):
        raise TimeoutError('synthetic')

    for invoke in (lambda p: 'not json', timeout):
        assert daily_synthesis.summary_fields('u', _day(), tz=timezone.utc, start=START, end=end, invoke=invoke) is None
    assert [(c['component'], c['from_mode'], c['to_mode'], c['reason'], c['outcome']) for c in calls] == [
        ('other', 'daily_synthesis_v2', 'legacy_daily_summary', 'malformed', 'degraded'),
        ('other', 'daily_synthesis_v2', 'legacy_daily_summary', 'timeout', 'degraded'),
    ]
    calls.clear()
    daily_synthesis.summary_fields(
        'u', _day(), tz=timezone.utc, start=START, end=end, invoke=lambda p: json.dumps(REPLY)
    )
    assert calls == []  # a served synthesis is not a fallback


def test_synthesis_overview_uses_the_canonical_summary_body():
    app_only = _episode(1, minutes=0)
    app_only.structured.overview = ''
    app_only.apps_results = [SimpleNamespace(content='Synthetic app summary.', app_id=None)]
    sections_only = _episode(2, minutes=10)
    sections_only.structured.overview = ''
    sections_only.structured.sections = [{'heading': 'Plan', 'body_markdown': 'Synthetic section body.'}]
    body = json.loads(daily_synthesis.messages([app_only, sections_only], [], timezone.utc)[-1][1])
    assert [row['overview'] for row in body['episodes']] == [
        'Synthetic app summary.',
        '## Plan\n\nSynthetic section body.',
    ]


def test_synthesis_keeps_carried_conversations_and_drops_only_future_skew():
    end = START + timedelta(hours=12)
    carried = _episode(1, minutes=-60 * 30)  # unfinished at the previous recap, carried by id into this window
    future = _episode(2, minutes=60 * 17)  # more than four hours after the window ends
    episodes, _ = daily_synthesis.select([carried, future], START, end)
    assert [row.id for row in episodes] == ['synthetic-1']


def test_synthesis_leaves_out_sub_minimum_fragments_unless_they_carry_an_action_item():
    end = START + timedelta(hours=12)
    full, tasked, fragment = (_episode(number, minutes=10 * number) for number in (1, 2, 3))
    full.home_hidden_reason = 'conversation'
    tasked.home_hidden_reason = 'below_word_minimum'  # keeps its synthetic follow-up
    fragment.home_hidden_reason = 'uncertain_background_below_word_minimum'
    fragment.structured.action_items = []
    episodes, _ = daily_synthesis.select([full, tasked, fragment], START, end)
    assert [row.id for row in episodes] == ['synthetic-1', 'synthetic-2']


def test_synthesis_asks_for_up_to_ten_merged_threads_with_recall_and_subject_rules():
    prompt = daily_synthesis.DAILY_SYNTHESIS_SYSTEM_PROMPT
    assert '"threads": [{"ids"' in prompt
    assert 'up to 8-10' in prompt and 'targeting about 8' in prompt
    assert '"episodes": [{"id"' not in prompt
    assert '30 minutes or longer' in prompt and '3 or\n  more real conversation episodes' in prompt
    assert 'Media exclusion overrides the cluster rule' in prompt
    assert 'money, spend,\n  pricing, budgets, contracts, or hiring' in prompt
    assert 'share the same actual subject, never because they happened close together' in prompt
    assert 'Each episode id belongs to at most one thread' in prompt
    assert 'NEVER include media, film, TV, movie, podcast, bystander, or noise' in prompt


def test_synthesis_episodes_carry_rounded_duration():
    flagship = _episode(1, minutes=0)
    flagship.finished_at = flagship.started_at + timedelta(minutes=43, seconds=40)
    fragment = _episode(2, minutes=60)
    fragment.finished_at = fragment.started_at + timedelta(seconds=100)
    unknown = _episode(3, minutes=90)  # no finished_at
    skewed = _episode(4, minutes=120)
    skewed.finished_at = skewed.started_at - timedelta(minutes=1)
    body = json.loads(daily_synthesis.messages([flagship, fragment, unknown, skewed], [], timezone.utc)[-1][1])
    assert [row['duration'] for row in body['episodes']] == ['44m', '2m', '', '']


def test_synthesis_keeps_each_conversation_id_in_its_first_thread_only():
    day = [_episode(number, minutes=number) for number in range(1, 5)]
    end = START + timedelta(hours=12)
    threads = [
        {'ids': ['1', '2'], 'local_time': '09:01', 'title': 'Devices', 'one_liner': 'x'},
        {'ids': ['2', '3'], 'local_time': '09:03', 'title': 'Finances', 'one_liner': 'y'},
        {'ids': ['1', '2'], 'local_time': '09:04', 'title': 'Repeat', 'one_liner': 'z'},
        {'ids': ['4'], 'local_time': '09:04', 'title': 'Other', 'one_liner': 'w'},
    ]
    reply = {**REPLY, 'threads': threads}
    reply.pop('episodes')
    parsed = daily_synthesis.parse(json.dumps(reply))
    assert [t['ids'] for t in parsed['threads']] == [['1', '2'], ['3'], [], ['4']]
    fields = daily_synthesis.summary_fields(
        'u', day, tz=timezone.utc, start=START, end=end, invoke=lambda p: json.dumps(reply)
    )
    assert fields is not None
    assert [h['topic'] for h in fields['highlights']] == ['Devices', 'Finances', 'Other']
    assert [h['conversation_ids'] for h in fields['highlights']] == [
        ['synthetic-1', 'synthetic-2'],
        ['synthetic-3'],
        ['synthetic-4'],
    ]


def test_synthesis_threads_map_validated_ids_and_cap_at_ten():
    day = [_episode(number, minutes=number) for number in range(1, 15)]
    end = START + timedelta(hours=12)
    threads = [{'ids': ['1', '2', '2', '99'], 'local_time': '09:01', 'title': 'Merged', 'one_liner': 'One thread.'}]
    threads.append({'ids': ['77'], 'local_time': '09:02', 'title': 'Invented', 'one_liner': 'Nothing.'})
    threads += [{'ids': [str(n)], 'local_time': '10:00', 'title': f'T{n}', 'one_liner': 'x'} for n in range(3, 15)]
    reply = {**REPLY, 'threads': threads}
    reply.pop('episodes')
    fields = daily_synthesis.summary_fields(
        'u', day, tz=timezone.utc, start=START, end=end, invoke=lambda p: json.dumps(reply)
    )
    assert fields is not None
    highlights = fields['highlights']
    assert len(highlights) == daily_synthesis.MAX_THREADS == 10
    assert highlights[0]['conversation_ids'] == ['synthetic-1', 'synthetic-2']
    assert 'Invented' not in json.dumps(fields)
    supplied = {row.id for row in day}
    assert all(cid in supplied for h in highlights for cid in h['conversation_ids'])


def test_synthesis_preserves_overflow_links_and_labels_only_when_enabled(monkeypatch):
    day = [_episode(number, minutes=number) for number in range(1, 13)]
    reply = {**REPLY, 'threads': [dict(ids=[str(n)], title=f'Topic {n}', one_liner=f'Line {n}') for n in range(1, 13)]}
    parsed = daily_synthesis.parse(json.dumps(reply))
    result = daily_synthesis.to_summary_fields(parsed, day)['highlights']
    assert len(result) == 10
    assert result[-1]['conversation_ids'] == ['synthetic-10', 'synthetic-11', 'synthetic-12']
    assert 'Topic 12' in result[-1]['summary']
    monkeypatch.setenv(daily_synthesis.RECALL_ENV, 'off')
    old = daily_synthesis.to_summary_fields(parsed, day)['highlights']
    assert old[-1]['conversation_ids'] == ['synthetic-10']


def test_synthesis_with_no_usable_threads_still_serves_and_unknown_shapes_fall_back():
    end = START + timedelta(hours=12)
    reply = {**REPLY, 'threads': 'not a list'}
    reply.pop('episodes')
    fields = daily_synthesis.summary_fields(
        'u', _day(), tz=timezone.utc, start=START, end=end, invoke=lambda p: json.dumps(reply)
    )
    assert fields is not None and fields['highlights'] == []
    assert (
        daily_synthesis.summary_fields('u', _day(), tz=timezone.utc, start=START, end=end, invoke=lambda p: '') is None
    )


def test_synthesis_passes_the_depth_rule_as_its_own_system_message():
    prompts = []
    end = START + timedelta(hours=12)
    daily_synthesis.summary_fields(
        'u',
        _day(),
        tz=timezone.utc,
        start=START,
        end=end,
        depth_rule='DETAIL LEVEL: normal. day_narrative: synthetic',
        invoke=lambda p: prompts.append(p) or json.dumps(REPLY),
    )
    assert [role for role, _ in prompts[0]] == ['system', 'system', 'human']
    assert prompts[0][1] == ('system', 'DETAIL LEVEL: normal. day_narrative: synthetic')


@pytest.mark.parametrize('name', ['Synthetic Owner', '  Synthetic   Owner '])
def test_synthesis_names_the_owner_for_attribution(name):
    prompts = []
    end = START + timedelta(hours=12)
    daily_synthesis.summary_fields(
        'u',
        _day(),
        tz=timezone.utc,
        start=START,
        end=end,
        owner_name=name,
        invoke=lambda p: prompts.append(p) or json.dumps(REPLY),
    )
    assert [role for role, _ in prompts[0]] == ['system', 'system', 'human']
    assert prompts[0][1] == ('system', daily_synthesis.owner_rule('Synthetic Owner'))
    assert "The account owner's name is Synthetic Owner." in prompts[0][1][1]


@pytest.mark.parametrize('name', [None, '', '   ', 'The User'])
def test_synthesis_omits_an_unknown_owner_name(name):
    prompts = []
    end = START + timedelta(hours=12)
    daily_synthesis.summary_fields(
        'u',
        _day(),
        tz=timezone.utc,
        start=START,
        end=end,
        owner_name=name,
        invoke=lambda p: prompts.append(p) or json.dumps(REPLY),
    )
    assert [role for role, _ in prompts[0]] == ['system', 'human']
    assert "owner's name" not in json.dumps(prompts[0])


def test_retained_native_finish_card_survives_the_quality_guard():
    capture = recording('recording', 7, 15)
    recordings = {'recording': capture}
    native_lines = [line('recording', 7, 15)]
    (native_window,) = planner.windows([group(native_lines)], [[entry(1, title='Unclear speech')]])
    prior = planner.build('owner', native_window, recordings)
    receipt = policy.native_manual_notes_receipt(prior)
    prior.update(status='completed', v3_notes_written=True, **{policy.NATIVE_MANUAL_NOTES_VISIBILITY: receipt})
    capture['record_upload_revision'] = 8
    (natural,) = planner.windows([group(native_lines, native=False)], [[entry(1, title='Unclear speech')]])
    fresh = planner.build('owner', natural, recordings)
    retained = planner.build('owner', natural, recordings, prior)
    assert fresh['home_hidden']
    assert retained['home_hidden'] is False and retained[policy.NATIVE_MANUAL_NOTES_VISIBILITY] == receipt


def test_integration_redaction_strips_owner_profile_compared_receipt():
    from models.conversation import ConversationSpeakers
    from utils.conversations.render import conversation_to_dict, redact_conversation_for_integration

    conv = _processed(
        speaker_resolution=ConversationSpeakers(
            status='resolved',
            version=1,
            participant_speaker_ids=[0],
            owner_profile_compared=True,
        ),
    )
    raw = conv.model_dump()
    assert raw['speaker_resolution'].get('owner_profile_compared') is True
    assert 'owner_profile_compared' not in redact_conversation_for_integration(raw)['speaker_resolution']
    assert (
        'owner_profile_compared'
        not in redact_conversation_for_integration(conversation_to_dict(conv))['speaker_resolution']
    )


@pytest.mark.parametrize(
    'title',
    [
        'Unclear Japanese Fragment',
        'Unclear Swedish Speech',
        'Unclear Japanese and Swedish Speech',
        'Unclear Multilingual Speech',
        'Unclear Foreign-Language Audio',
        'Brief Multilingual Room Talk',
    ],
)
def test_sparse_script_placeholders_require_usable_clocks_and_restore(title):
    segments = [
        TranscriptSegment(is_user=False, text='かな漢字です' * 2, start=i * 40, end=i * 40 + 1) for i in range(6)
    ]
    row = _processed(
        structured=Structured(title=title), transcript_segments=segments, finished_at=START + timedelta(minutes=4)
    )
    admission.apply_at_write(row, ProcessingTrigger.SYNC_UPDATE, user_kept=False)
    assert row.home_hidden_reason == 'fragment_title'
    row.transcript_segments[-1].text += ' a substantive addition' * 30
    admission.apply_at_write(row, ProcessingTrigger.SYNC_UPDATE, user_kept=False)
    assert not row.home_hidden
    assert (
        admission.home_hide_reason(title=title, words=72, seconds=240, manual_end=False, segments=[{'text': 'かな'}])
        is None
    )


@pytest.mark.parametrize(
    'title,continuous,manual,curated,hidden',
    [
        ('Unclear Japanese Speech', False, False, False, True),
        ('Unclear Japanese Speech', True, False, False, False),
        ('Japanese lessons for the Swedish exchange', False, False, False, False),
        ('Unclear Japanese Speech', False, True, False, False),
        ('Unclear Japanese Speech', False, False, True, False),
    ],
)
def test_planner_sparse_script_admission(monkeypatch, title, continuous, manual, curated, hidden):
    monkeypatch.setattr(planner, 'home_lists_short', lambda: True)
    capture = recording('r', 0, 240)
    lines = []
    for i in range(6):
        entry_line = line('r', i * 40, i * 40 + (40 if continuous else 1))
        entry_line['text'] = entry_line['segment']['text'] = f'日本語の授業で漢字を学びます lesson {i}'
        lines.append(entry_line)
    (window,) = planner.windows([group(lines, legacy=manual, native=False)], [[entry(1, title=title)]])
    recordings = {'r': capture}
    row = planner.build('u', window, recordings)
    if curated:
        row['starred'] = True
        row = planner.build('u', window, recordings, row)
    assert row['home_hidden'] is hidden


def test_sparse_script_placeholder_hides_velma_25s_spans_and_keeps_real_cjk_rate():
    # Real Dec 7 0803044d shape: 1132.47s envelope, 12 Velma ~25s spans (~19% coverage, last end 1132.5s), 70 script words.
    velma_long = [
        TranscriptSegment(is_user=False, text='ただいま。' if i % 2 else 'Hmm.', start=i * 94.0, end=i * 94.0 + 18.0)
        for i in range(11)
    ] + [TranscriptSegment(is_user=False, text='いただきます。', start=1131.8, end=1132.5)]
    assert (
        admission.home_hide_reason(
            title='Unclear Japanese Fragment',
            words=70,
            seconds=1132.47,
            manual_end=False,
            segments=velma_long,
        )
        == admission.FRAGMENT_TITLE_REASON
    )
    # Real Dec 6 13924b6d shape: 202.2s envelope, 5 Velma ~25s spans (~50% coverage), 78 script words, 20 whitespace tokens.
    velma_brief = [
        TranscriptSegment(is_user=False, text='Takk for at du sa pa! うん。', start=0.0, end=25.0),
        TranscriptSegment(is_user=False, text='フフフ。', start=25.0, end=53.6),
        TranscriptSegment(is_user=False, text='例えば、このような状況ではありません。', start=125.0, end=165.0),
    ]
    assert (
        admission.home_hide_reason(
            title='Brief Multilingual Room Talk',
            words=78,
            seconds=202.2,
            manual_end=False,
            segments=velma_brief,
        )
        == admission.FRAGMENT_TITLE_REASON
    )
    # Dense real CJK speech (1.6 script-words/sec) stays visible even with a generic title and 50% coverage.
    dense_cjk = [
        TranscriptSegment(is_user=False, text='我们今天讨论一下产品发布的进度安排和具体指标' * 3, start=0.0, end=45.0),
        TranscriptSegment(is_user=False, text='好的我等下把文档整理完发给大家一起确认' * 3, start=60.0, end=105.0),
    ]
    assert (
        admission.home_hide_reason(
            title='Unclear Chinese Speech',
            words=320,
            seconds=200.0,
            manual_end=False,
            segments=dense_cjk,
        )
        is None
    )


def _timed_episode(number: int, start_min: int, dur_min: int, title: str, overview: str = 'Details.'):
    row = _episode(number, minutes=start_min)
    row.finished_at = row.started_at + timedelta(minutes=dur_min)
    row.structured.title = title
    row.structured.overview = overview
    return row


def test_daily_recall_short_cluster_and_isolated_money_without_passive_content(monkeypatch):
    day = [_timed_episode(i, i * 5, 3, f'Session {i}') for i in range(1, 4)]
    day[0].structured.title = 'Invoice review'
    day += [
        _timed_episode(4, 120, 4, 'Travel', 'The budget was approved.'),
        _timed_episode(5, 126, 2, 'Coffee', 'Spend time with family.'),
        _timed_episode(6, 210, 2, 'Payroll'),
    ]
    day[-1].kind = 'media'
    reply = {**REPLY, 'threads': []}

    def run():
        return daily_synthesis.summary_fields(
            'u', day, tz=timezone.utc, start=START, end=START + timedelta(hours=6), invoke=lambda p: json.dumps(reply)
        )['highlights']

    highlights = run()
    assert [h['conversation_ids'] for h in highlights] == [
        ['synthetic-1', 'synthetic-2', 'synthetic-3'],
        ['synthetic-4'],
    ]
    assert 'Invoice review' in highlights[0]['topic']
    monkeypatch.setenv(daily_synthesis.RECALL_ENV, 'off')
    assert run() == []


def test_synthesis_recall_guard_rescues_omitted_major_episode_and_cluster_in_order():
    end = START + timedelta(hours=12)
    day = [
        _timed_episode(1, 0, 15, 'Morning sync', 'Short morning check-in.'),
        _timed_episode(2, 60, 44, 'Design deep dive', 'Reviewed the full architecture roadmap.'),
        _timed_episode(3, 180, 10, 'Passing chat', 'Quick hallway hello.'),
        _timed_episode(4, 300, 12, 'Evening event part 1', 'Opening talk.'),
        _timed_episode(5, 318, 25, 'Evening event main', 'Main panel on platform strategy.'),
        _timed_episode(6, 350, 10, 'Evening event wrap', 'Wrap-up Q&A.'),
        _timed_episode(7, 480, 15, 'Late wrap', 'Final check-in.'),
    ]
    reply = {
        **REPLY,
        'threads': [
            {'ids': ['1'], 'local_time': '09:00', 'title': 'Morning sync', 'one_liner': 'Checked in.'},
            {'ids': ['7'], 'local_time': '17:00', 'title': 'Late wrap', 'one_liner': 'Wrapped up.'},
        ],
    }
    reply.pop('episodes')
    fields = daily_synthesis.summary_fields(
        'u', day, tz=timezone.utc, start=START, end=end, invoke=lambda p: json.dumps(reply)
    )
    assert fields is not None
    # Episode 2 (44m) and cluster 4+5+6 (3 episodes, 47m) are rescued in chronological order; 10m episode 3 stays omitted.
    assert [h['conversation_ids'] for h in fields['highlights']] == [
        ['synthetic-1'],
        ['synthetic-2'],
        ['synthetic-4', 'synthetic-5', 'synthetic-6'],
        ['synthetic-7'],
    ]
    assert fields['highlights'][1]['topic'] == 'Design deep dive'
    assert fields['highlights'][2]['topic'] == 'Evening event main'


def test_synthesis_recall_guard_notes_omitted_major_event_in_overview_when_slots_full():
    end = START + timedelta(hours=14)
    day = [_timed_episode(n, n * 35, 10, f'Topic {n}') for n in range(1, 11)] + [
        _timed_episode(11, 400, 45, 'Founder dinner', 'Long evening founder session.')
    ]
    reply = {
        **REPLY,
        'threads': [
            {'ids': [str(n)], 'local_time': '10:00', 'title': f'Topic {n}', 'one_liner': 'Covered.'}
            for n in range(1, 11)
        ],
    }
    reply.pop('episodes')
    fields = daily_synthesis.summary_fields(
        'u', day, tz=timezone.utc, start=START, end=end, invoke=lambda p: json.dumps(reply)
    )
    assert fields is not None
    assert len(fields['highlights']) == daily_synthesis.MAX_THREADS == 10
    assert '- Founder dinner (45m)' in fields['overview']
    assert fields['overview'].endswith('Dictated two synthetic notes.')


def _sparse_kana(*, owner=False):
    # 6 one-second spans across 240 s (2.5% coverage), 12 script words each: a phantom placeholder.
    return [
        {'text': 'かなかなです' * 2, 'start': i * 40.0, 'end': i * 40.0 + 1.0, 'is_user': owner and i == 0}
        for i in range(6)
    ]


@pytest.mark.parametrize(
    'changes,expected',
    [
        ({}, admission.FRAGMENT_TITLE_REASON),
        ({'title': 'Japanese Activity Discussion'}, admission.FRAGMENT_TITLE_REASON),
        ({'outline_kind': 'conversation'}, None),
        ({'outline_kind': None}, None),
        ({'segments': _sparse_kana(owner=True)}, None),
        ({'manual_end': True}, None),
        ({'seconds': 80.0}, None),
        ({'words': 150}, None),
    ],
)
def test_background_outline_hides_sparse_script_whatever_its_title(changes, expected):
    args = dict(
        title='Brief Japanese Speech',
        words=72,
        seconds=240.0,
        manual_end=False,
        segments=_sparse_kana(),
        outline_kind='background',
    )
    assert admission.home_hide_reason(**{**args, **changes}) == expected


def test_background_outline_keeps_normal_rate_mandarin_and_english(monkeypatch):
    # Real CJK speech runs at >= 1.56 script-words/s; English has no unspaced script.
    mandarin = [
        {'text': '我们今天讨论一下产品发布的进度安排和具体指标' * 3, 'start': 0.0, 'end': 45.0, 'is_user': False},
        {'text': '好的我等下把文档整理完发给大家一起确认' * 3, 'start': 60.0, 'end': 105.0, 'is_user': False},
    ]
    english = [
        {'text': 'we can ship it on friday', 'start': i * 40.0, 'end': i * 40.0 + 1, 'is_user': False} for i in range(6)
    ]
    for segments, words in ((mandarin, 320), (english, 36)):
        assert (
            admission.home_hide_reason(
                title='Brief Chinese Speech',
                words=words,
                seconds=200.0,
                manual_end=False,
                segments=segments,
                outline_kind='background',
            )
            is None
        )
    off(monkeypatch, v3_config.QUALITY_GUARDS_ENV)
    assert (
        admission.home_hide_reason(
            title='Brief Japanese Speech',
            words=72,
            seconds=240.0,
            manual_end=False,
            segments=_sparse_kana(),
            outline_kind='background',
        )
        is None
    )


@pytest.mark.parametrize(
    'kind,continuous,manual,hidden',
    [
        ('background', False, False, True),
        ('conversation', False, False, False),
        ('background', True, False, False),
        ('background', False, True, False),
    ],
)
def test_planner_hides_background_sparse_script_with_a_non_fragment_title(
    monkeypatch, kind, continuous, manual, hidden
):
    monkeypatch.setattr(planner, 'home_lists_short', lambda: True)
    lines = []
    for i in range(6):
        entry_line = line('r', i * 40, i * 40 + (40 if continuous else 1))
        entry_line['text'] = entry_line['segment']['text'] = f'日本語の授業で漢字を学びます lesson {i}'
        lines.append(entry_line)
    (window,) = planner.windows(
        [group(lines, legacy=manual, native=False)], [[entry(1, title='Brief Japanese Speech', kind=kind)]]
    )
    row = planner.build('u', window, {'r': recording('r', 0, 240)})
    assert row['home_hidden'] is hidden
    if hidden:
        assert row['home_hidden_reason'] == admission.FRAGMENT_TITLE_REASON
