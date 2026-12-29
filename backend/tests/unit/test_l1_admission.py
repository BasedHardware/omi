"""L1 admission: noise rows and short owner speech never buy a model call."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from firebase_admin.auth import UserNotFoundError

from config.memory_l1_admission import L1_FIRST_DAY_MIN_OWNER_WORDS, L1_MIN_OWNER_WORDS
from config.on_demand_gates import ACTIVITY_WINDOW_SECONDS
from models.transcript_segment import TranscriptSegment
from tests.unit.test_process_conversation_free_tier_branch import _existing_desktop, pc
from utils import feature_activity
from utils.conversations import l1_admission


def segment(sid: str, words: int, *, voice: int = 0, owner: bool = True) -> TranscriptSegment:
    return TranscriptSegment(
        id=sid,
        speaker_id=voice,
        speaker_id_scope='synthetic:0',
        text=' '.join(['word'] * words),
        is_user=owner,
        speaker_identity_status='user' if owner else 'unknown',
        speaker_match_source='conversation_voice' if owner else None,
        start=0.0,
        end=5.0,
    )


def test_noise_content_kind_skips():
    conversation = _existing_desktop('noise-kind')
    conversation.content_kind = 'noise'
    assert l1_admission.skip_reason(conversation) == l1_admission.NOISE


def test_media_content_kind_skips():
    conversation = _existing_desktop('media-kind')
    conversation.content_kind = 'media'
    assert l1_admission.skip_reason(conversation) == l1_admission.NOISE


def test_server_minimum_skips():
    conversation = _existing_desktop('minimum')
    conversation.structured.title_provenance = 'server_minimum'
    assert l1_admission.skip_reason(conversation) == l1_admission.NOISE


def test_short_owner_speech_skips():
    conversation = _existing_desktop('short-owner')
    conversation.transcript_segments = [segment('owner', L1_MIN_OWNER_WORDS - 1)]
    assert l1_admission.skip_reason(conversation) == l1_admission.SHORT_OWNER_SPEECH


def test_owner_speech_at_the_floor_still_extracts():
    conversation = _existing_desktop('at-floor')
    conversation.transcript_segments = [segment('owner', L1_MIN_OWNER_WORDS)]
    assert l1_admission.skip_reason(conversation) is None


def test_unknown_owner_uses_the_transcript_total_as_an_upper_bound():
    short = _existing_desktop('unknown-short')
    short.transcript_segments = [segment('other', L1_MIN_OWNER_WORDS - 1, owner=False)]
    assert l1_admission.skip_reason(short) == l1_admission.SHORT_OWNER_SPEECH

    long = _existing_desktop('unknown-long')
    long.transcript_segments = [segment('other', L1_MIN_OWNER_WORDS, owner=False)]
    assert l1_admission.skip_reason(long) is None


def test_owner_words_are_measured_not_the_whole_transcript():
    conversation = _existing_desktop('owner-plus-other')
    conversation.transcript_segments = [
        segment('owner', L1_MIN_OWNER_WORDS - 1),
        segment('other', 200, voice=1, owner=False),
    ]
    assert l1_admission.skip_reason(conversation) == l1_admission.SHORT_OWNER_SPEECH


def test_curated_row_never_skips():
    conversation = _existing_desktop('curated')
    conversation.user_title = 'My own title'
    conversation.transcript_segments = [segment('owner', 1)]
    assert l1_admission.skip_reason(conversation) is None


def test_external_integration_ignores_the_word_floor():
    conversation = _existing_desktop('imported')
    conversation.source = 'external_integration'
    conversation.transcript_segments = []
    assert l1_admission.skip_reason(conversation) is None


def test_kill_switch_off_restores_extraction(monkeypatch):
    monkeypatch.setenv('EPISODE_COMPOSER_REUSE', 'false')
    conversation = _existing_desktop('kill-switch')
    conversation.content_kind = 'noise'
    conversation.transcript_segments = [segment('owner', 1)]
    # R-20261026-02 keeps a noise card out whatever EPISODE_COMPOSER_REUSE says; its own switch reopens it.
    assert l1_admission.skip_reason(conversation) == l1_admission.NOISE
    monkeypatch.setenv('CONVERSATIONS_R20261026_02_V3_GATE', 'off')
    assert l1_admission.skip_reason(conversation) is None


def _admission_spies(monkeypatch, pc):
    service = MagicMock()
    monkeypatch.setattr(pc, 'MemoryService', lambda **_: service)
    monkeypatch.setattr(pc, '_sweep_owned_writer_mode', lambda _: None)
    inner = MagicMock(return_value=MagicMock(count=0))
    monkeypatch.setattr(pc, '_extract_memories_inner', inner)
    return service, inner


def test_extract_memories_skips_noise_before_the_paid_call(monkeypatch, pc):
    monkeypatch.setenv('MEDIA_NOISE_MODE', 'off')
    monkeypatch.setenv('SPEAKER_EVIDENCE_MODE', 'off')
    service, inner = _admission_spies(monkeypatch, pc)
    conversation = _existing_desktop('noise-row')
    conversation.content_kind = 'noise'
    pc.extract_memories('synthetic', conversation)
    inner.assert_not_called()
    service.replace_conversation_memories.assert_not_called()


def test_extract_memories_skips_short_owner_speech(monkeypatch, pc):
    monkeypatch.setenv('MEDIA_NOISE_MODE', 'off')
    monkeypatch.setenv('SPEAKER_EVIDENCE_MODE', 'off')
    _, inner = _admission_spies(monkeypatch, pc)
    conversation = _existing_desktop('short-row')
    conversation.transcript_segments = [segment('owner', 3)]
    pc.extract_memories('synthetic', conversation)
    inner.assert_not_called()


def test_extract_memories_still_extracts_non_noise_rows(monkeypatch, pc):
    monkeypatch.setenv('MEDIA_NOISE_MODE', 'off')
    monkeypatch.setenv('SPEAKER_EVIDENCE_MODE', 'off')
    _, inner = _admission_spies(monkeypatch, pc)
    conversation = _existing_desktop('real-row')
    conversation.transcript_segments = [segment('owner', L1_MIN_OWNER_WORDS + 10)]
    pc.extract_memories('synthetic', conversation)
    inner.assert_called_once()


@pytest.fixture(autouse=True)
def _forget_sign_up_times():
    l1_admission._signed_up_at.cache_clear()


def _signed_up(monkeypatch, conversation, *, before: timedelta) -> MagicMock:
    """The account was created this long before the conversation started."""
    created = MagicMock(return_value=(conversation.started_at - before).timestamp())
    monkeypatch.setattr(l1_admission, 'account_created_at', created)
    return created


@pytest.mark.parametrize(
    ('before', 'words', 'skipped'),
    [
        (timedelta(minutes=3), L1_FIRST_DAY_MIN_OWNER_WORDS, False),
        (timedelta(hours=23, minutes=59), L1_MIN_OWNER_WORDS - 1, False),
        (timedelta(minutes=3), L1_FIRST_DAY_MIN_OWNER_WORDS - 1, True),
        (timedelta(hours=24), L1_MIN_OWNER_WORDS - 1, True),
        # Recorded before the account existed: an import, not a first recording.
        (timedelta(minutes=-1), L1_MIN_OWNER_WORDS - 1, True),
    ],
)
def test_first_day_lowers_the_word_floor(monkeypatch, before, words, skipped):
    conversation = _existing_desktop('first-day')
    conversation.transcript_segments = [segment('owner', words)]
    _signed_up(monkeypatch, conversation, before=before)
    assert l1_admission.skip('synthetic', conversation) is skipped


def test_first_day_noise_still_skips_without_reading_the_account(monkeypatch):
    conversation = _existing_desktop('first-day-noise')
    conversation.structured.title_provenance = 'server_minimum'
    conversation.transcript_segments = [segment('owner', L1_MIN_OWNER_WORDS - 1)]
    created = _signed_up(monkeypatch, conversation, before=timedelta(minutes=3))
    assert l1_admission.skip('synthetic', conversation) is True
    created.assert_not_called()


def test_admitted_speech_never_reads_the_account(monkeypatch):
    conversation = _existing_desktop('long-enough')
    conversation.transcript_segments = [segment('owner', L1_MIN_OWNER_WORDS)]
    created = _signed_up(monkeypatch, conversation, before=timedelta(days=90))
    assert l1_admission.skip('synthetic', conversation) is False
    created.assert_not_called()


def test_unreadable_account_age_keeps_the_normal_floor(monkeypatch):
    conversation = _existing_desktop('age-unavailable')
    conversation.transcript_segments = [segment('owner', L1_MIN_OWNER_WORDS - 1)]
    monkeypatch.setattr(l1_admission, 'account_created_at', MagicMock(side_effect=ValueError('unavailable')))
    assert l1_admission.skip('synthetic', conversation) is True


def test_extract_memories_reaches_the_model_on_the_first_day(monkeypatch, pc):
    monkeypatch.setenv('MEDIA_NOISE_MODE', 'off')
    monkeypatch.setenv('SPEAKER_EVIDENCE_MODE', 'off')
    _, inner = _admission_spies(monkeypatch, pc)
    conversation = _existing_desktop('first-recording')
    conversation.transcript_segments = [segment('owner', 13)]
    _signed_up(monkeypatch, conversation, before=timedelta(minutes=5))
    pc.extract_memories('synthetic', conversation)
    inner.assert_called_once()


def _long_row(cid: str):
    conversation = _existing_desktop(cid)
    conversation.transcript_segments = [segment('owner', L1_MIN_OWNER_WORDS + 10)]
    return conversation


def test_owner_without_mcp_or_chat_activity_is_skipped(monkeypatch):
    seen = []
    monkeypatch.setattr(l1_admission, 'recently_active', lambda uid, features: seen.append(features) or False)
    conversation = _long_row('inactive')
    _signed_up(monkeypatch, conversation, before=timedelta(days=90))
    assert l1_admission.skip('synthetic', conversation) is True
    assert seen == [('mcp', 'chat')]


@pytest.mark.parametrize('words', [L1_FIRST_DAY_MIN_OWNER_WORDS, L1_MIN_OWNER_WORDS + 10])
@pytest.mark.parametrize(
    ('before', 'skipped'),
    [
        (timedelta(0), False),
        (timedelta(minutes=5), False),
        (timedelta(hours=23, minutes=59), False),
        (timedelta(hours=24), True),
        (timedelta(days=30), True),
        # Recorded before the account existed: an import, not a first recording.
        (timedelta(minutes=-1), True),
    ],
)
def test_first_day_extracts_without_mcp_or_chat_activity(monkeypatch, before, skipped, words):
    monkeypatch.setattr(l1_admission, 'recently_active', MagicMock(return_value=False))
    conversation = _existing_desktop('first-day-inactive')
    conversation.transcript_segments = [segment('owner', words)]
    created = _signed_up(monkeypatch, conversation, before=before)
    assert l1_admission.skip('synthetic', conversation) is skipped
    created.assert_called_once()


@pytest.mark.parametrize(
    ('since_marker_start', 'before', 'skipped'),
    [
        (ACTIVITY_WINDOW_SECONDS - 1, timedelta(minutes=5), False),
        (ACTIVITY_WINDOW_SECONDS, timedelta(minutes=5), False),
        (ACTIVITY_WINDOW_SECONDS - 1, timedelta(days=2), False),
        (ACTIVITY_WINDOW_SECONDS, timedelta(days=2), True),
    ],
)
def test_first_day_survives_the_end_of_the_marker_warm_up(monkeypatch, since_marker_start, before, skipped):
    now = 2_000_000_000.0
    monkeypatch.setattr(feature_activity, 'time', SimpleNamespace(time=lambda: now))
    monkeypatch.setattr(
        feature_activity.activity_db, 'read', lambda uid, features: (int(now - since_marker_start), False)
    )
    conversation = _long_row('warm-up')
    _signed_up(monkeypatch, conversation, before=before)
    assert l1_admission.skip('synthetic', conversation) is skipped


def test_unreadable_account_age_extracts_and_is_read_again(monkeypatch):
    # A skipped conversation is never extracted later, so an Auth outage must not decide it.
    monkeypatch.setattr(l1_admission, 'recently_active', MagicMock(return_value=False))
    conversation = _long_row('age-unavailable-inactive')
    monkeypatch.setattr(l1_admission, 'account_created_at', MagicMock(side_effect=ConnectionError('unavailable')))
    assert l1_admission.skip('synthetic', conversation) is False
    _signed_up(monkeypatch, conversation, before=timedelta(days=90))
    assert l1_admission.skip('synthetic', conversation) is True


@pytest.mark.parametrize('answer', [UserNotFoundError('gone'), ValueError('no creation time')])
def test_an_account_without_a_sign_up_time_keeps_the_activity_gate(monkeypatch, answer):
    # Retrying never changes this answer, so it must not admit every later recording.
    monkeypatch.setattr(l1_admission, 'recently_active', MagicMock(return_value=False))
    monkeypatch.setattr(l1_admission, 'account_created_at', MagicMock(side_effect=answer))
    assert [l1_admission.skip('synthetic', _long_row(f'gone-{day}')) for day in (1, 45, 90)] == [True] * 3


@pytest.mark.parametrize('words', [L1_FIRST_DAY_MIN_OWNER_WORDS, L1_MIN_OWNER_WORDS + 10])
@pytest.mark.parametrize('marks', [{'source': 'external_integration'}, {'imported': True}])
def test_imported_text_on_the_first_day_keeps_the_activity_gate(monkeypatch, marks, words):
    monkeypatch.setattr(l1_admission, 'recently_active', MagicMock(return_value=False))
    conversation = _existing_desktop('imported-first-day')
    conversation.transcript_segments = [segment('owner', words)]
    for name, value in marks.items():
        setattr(conversation, name, value)
    _signed_up(monkeypatch, conversation, before=timedelta(minutes=5))
    assert l1_admission.skip('synthetic', conversation) is True


def test_sign_up_time_is_read_once_per_owner(monkeypatch):
    monkeypatch.setattr(l1_admission, 'recently_active', MagicMock(return_value=False))
    conversation = _long_row('repeat')
    created = _signed_up(monkeypatch, conversation, before=timedelta(days=90))
    assert [l1_admission.skip('synthetic', conversation) for _ in range(3)] == [True] * 3
    created.assert_called_once()


def test_active_owner_never_reads_the_account(monkeypatch):
    monkeypatch.setattr(l1_admission, 'recently_active', MagicMock(return_value=True))
    conversation = _long_row('active-no-account-read')
    created = _signed_up(monkeypatch, conversation, before=timedelta(days=90))
    assert l1_admission.skip('synthetic', conversation) is False
    created.assert_not_called()


def test_active_owner_still_extracts(monkeypatch):
    monkeypatch.setattr(l1_admission, 'recently_active', lambda uid, features: True)
    assert l1_admission.skip('synthetic', _long_row('active')) is False


def test_kept_row_extracts_for_an_inactive_owner(monkeypatch):
    monkeypatch.setattr(l1_admission, 'recently_active', MagicMock(return_value=False))
    conversation = _long_row('starred')
    conversation.starred = True
    assert l1_admission.skip('synthetic', conversation) is False


def test_activity_gate_kill_switch_restores_eager_extraction(monkeypatch):
    monkeypatch.setenv('OMI_MEMORY_L1_ACTIVE_ONLY_ENABLED', 'false')
    read = MagicMock(return_value=False)
    monkeypatch.setattr(l1_admission, 'recently_active', read)
    assert l1_admission.skip('synthetic', _long_row('switch-off')) is False
    read.assert_not_called()


def test_noise_row_skips_without_reading_activity(monkeypatch):
    read = MagicMock(return_value=True)
    monkeypatch.setattr(l1_admission, 'recently_active', read)
    conversation = _existing_desktop('noise-before-activity')
    conversation.content_kind = 'noise'
    assert l1_admission.skip('synthetic', conversation) is True
    read.assert_not_called()
