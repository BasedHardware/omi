"""Old speech that joins a recording made on time gives a card with notes that is never announced as new."""

from datetime import timedelta

import pytest

from config import historical_tier
from database import summary_ready_push
from tests.unit.test_conversations_v3_review import AT, builder, source  # noqa: F401
from tests.unit.test_reliability_experiment_outline_keep_stored import passes  # noqa: F401
from utils.conversations.v3 import policy

END = AT + timedelta(seconds=10)
GATE = timedelta(hours=72)


def recording(landed, words=150, **updates):
    speech = [{'text': 'test words ' * words, 'start': 0, 'end': 10}]
    return source(transcript_segments=speech, v3_speech_landed_at=landed, **updates)


def announced(row):
    """The row after its notes settle, as the app delivery and the summary-ready push read it."""
    settled = {**row, 'v3_notes_written': True, 'v3_first_summary_stored': True, 'status': 'completed'}
    return policy.created_eligible(settled), summary_ready_push._early_conversation(row['id'], settled).summary_stored


@pytest.mark.parametrize('late,quiet', [(timedelta(minutes=1), False), (GATE, False), (GATE * 1.1, True)])
async def test_only_speech_past_the_historical_age_makes_a_new_card_quiet(passes, late, quiet):  # noqa: F811
    run, _, _ = passes
    (row,) = (await run({'r': recording(END + late)}))[4]
    assert bool(row.get('v3_quiet_repair')) is quiet
    assert announced(row) == (not quiet, not quiet)
    # The conversation still gets its notes.
    assert row['v3_process_pending'] and not row['home_hidden'] and row.get('processing_tier') is None


async def test_a_card_first_written_on_time_and_never_shown_stays_quiet_when_old_speech_reveals_it(
    passes,
):  # noqa: F811
    run, _, _ = passes
    (short,) = (await run({'r': recording(END, words=1)}))[4]
    assert short['home_hidden'] and not short.get('v3_quiet_repair')
    stored = {**short, 'v3_notes_written': True, 'v3_process_pending': False}
    (row,) = (await run({'r': recording(END + GATE * 2)}, existing={short['id']: stored}))[4]
    assert row['id'] == short['id'] and row['v3_quiet_repair'] and not row.get('v3_created_pending')
    assert announced(row) == (False, False)


async def test_a_card_already_announced_is_left_as_it_is(passes):  # noqa: F811
    run, _, _ = passes
    (first,) = (await run({'r': recording(END)}))[4]
    stored = {**first, 'v3_notes_written': True, 'v3_process_pending': False, 'v3_created_delivered_at': END}
    (row,) = (await run({'r': recording(END + GATE * 2, words=400)}, existing={first['id']: stored}))[4]
    assert row['id'] == first['id'] and not row.get('v3_quiet_repair')
    assert not policy.created_eligible(row)


async def test_the_historical_kill_switch_restores_ordinary_cards(passes, monkeypatch):  # noqa: F811
    monkeypatch.setenv(historical_tier.TIER_ENABLED_ENV, 'false')
    run, _, _ = passes
    (row,) = (await run({'r': recording(END + GATE * 2)}))[4]
    assert not row.get('v3_quiet_repair') and announced(row) == (True, True)
