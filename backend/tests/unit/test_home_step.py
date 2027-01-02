"""Home row contract: server-classified home_step on list reads (hermetic)."""

from datetime import datetime, timedelta, timezone

import pytest

from models.conversation import Conversation
from utils.conversations import home_step, home_titles
from utils.conversations.summary_delivery import EMPTY_BLOCKED_REASONS

NOW = datetime.now(timezone.utc)


def row(**updates):
    base = {
        'id': 'a',
        'status': 'completed',
        'created_at': NOW - timedelta(hours=1),
        'started_at': NOW - timedelta(hours=1),
        'finished_at': NOW - timedelta(minutes=50),
        'structured': {'title': 'Lunch with the team', 'overview': 'We talked.'},
    }
    base.update(updates)
    return base


def minimum(title='Mm-hmm.', **updates):
    """A stand-in title on a row that still owes its summary."""
    updates.setdefault('summary_due_at', NOW.timestamp())
    return row(structured={'title': title, 'overview': '', 'title_provenance': 'server_minimum'}, **updates)


@pytest.mark.parametrize(
    'data,expected',
    [
        (row(), 'ready'),
        (minimum(), 'writing_notes'),
        (minimum('Recording · 9:38 AM'), 'writing_notes'),
        (minimum(summary_blocked_reason='content_below_floor'), 'noise'),
        (minimum(user_title='Mine'), 'ready'),
        (minimum(starred=True, summary_blocked_reason='content_below_floor'), 'ready'),
        (minimum(finalization_status='dead_letter'), 'failed'),
        (minimum(summary_retryable=True), 'failed'),
        (row(structured={'title': '', 'overview': ''}), 'noise'),
        (row(status='processing', structured={'title': '', 'overview': ''}), 'transcribing'),
        (row(status='processing'), 'writing_notes'),
        (row(status='in_progress'), None),
    ],
)
def test_classify(data, expected):
    assert home_step.classify(data) == expected


def test_older_v3_preview_keeps_its_individual_home_card_and_outline():
    preview = row(
        status='processing',
        v3_derived=True,
        tile_state='live',
        structured={'title': 'Preview', 'emoji': '🌲', 'overview': 'Outline'},
    )
    projected = home_step.project(preview)
    assert projected['home_step'] == 'ready'
    assert projected['structured'] == preview['structured']
    assert home_step.classify({**preview, 'tile_state': 'writing'}) == 'writing_notes'
    assert home_step.classify({**preview, 'finished_at': NOW - timedelta(days=1)}) == 'failed'


def test_debt_past_the_repair_age_gate_is_not_writing_notes_forever(monkeypatch):
    """2026-11-30 Activity screenshot: Oct captures stamped with debt days later stayed Writing notes."""
    monkeypatch.setenv('ENRICHMENT_MAX_AGE_HOURS', '72')
    old = NOW - timedelta(days=50)
    stand_in = minimum(
        'Buy the half wear stuff.',
        created_at=old,
        started_at=old,
        finished_at=old,
        summary_first_pending_at=(NOW - timedelta(days=40)).timestamp(),
        summary_due_at=(NOW - timedelta(days=40)).timestamp(),
    )
    # A final stand-in title takes its settled disposition: noise.
    assert home_step.classify(stand_in) == 'noise'
    # Either clock past the gate closes the window: created_at alone parks it.
    fresh_pending = {**stand_in, 'summary_first_pending_at': NOW.timestamp(), 'summary_due_at': NOW.timestamp()}
    assert home_step.classify(fresh_pending) == 'noise'
    # Row-level projection provenance keeps the speech on Home as a finished card.
    projected = {
        **stand_in,
        'structured': {'title': '', 'overview': ''},
        'summary_title_provenance': 'server_minimum',
    }
    assert home_step.classify(projected) == 'ready'
    # A summary that does land still wins.
    assert home_step.classify({**stand_in, 'summary_output_present': True}) == 'ready'


def test_debt_inside_the_repair_window_still_writes_notes(monkeypatch):
    monkeypatch.setenv('ENRICHMENT_MAX_AGE_HOURS', '72')
    recent = NOW - timedelta(hours=60)
    data = minimum(created_at=recent, summary_first_pending_at=recent.timestamp(), summary_due_at=recent.timestamp())
    assert home_step.classify(data) == 'writing_notes'
    # A disabled age gate (0 hours) never closes the window.
    monkeypatch.setenv('ENRICHMENT_MAX_AGE_HOURS', '0')
    assert home_step.classify(minimum(created_at=NOW - timedelta(days=50))) == 'writing_notes'


def test_open_first_week_window_keeps_old_debt_waiting(monkeypatch):
    monkeypatch.setenv('ENRICHMENT_MAX_AGE_HOURS', '72')
    monkeypatch.setenv('FIRST_WEEK_SUMMARY_GUARANTEE_ENABLED', 'true')
    old = NOW - timedelta(days=5)
    data = minimum(created_at=old, first_week_summary={'window_end_at': (NOW + timedelta(days=2)).timestamp()})
    assert home_step.classify(data) == 'writing_notes'
    closed = {**data, 'first_week_summary': {'window_end_at': (NOW - timedelta(hours=1)).timestamp()}}
    assert home_step.classify(closed) == 'noise'


def test_row_level_projection_provenance_is_writing_notes_without_structured_provenance():
    stamped = row(
        structured={'title': '', 'overview': ''},
        summary_title_provenance='server_minimum',
        summary_due_at=NOW.timestamp(),
    )
    assert home_step.classify(stamped) == 'writing_notes'
    # No debt means no summary will ever come: never present Writing notes
    # forever. The projection stamps the row alone only when transcript text
    # landed, so the row stays on Home as a finished card instead of noise.
    assert home_step.classify({**stamped, 'summary_due_at': None}) == 'ready'
    # An intake stand-in title with no debt is still final noise.
    stand_in = {**stamped, 'structured': {'title': 'Mm-hmm.', 'overview': '', 'title_provenance': 'server_minimum'}}
    assert home_step.classify({**stand_in, 'summary_due_at': None}) == 'noise'


def test_restamped_finished_title_is_never_processing_forever():
    """GLM P1 on #24732: neutralize re-stamps server_minimum on read for finished rows."""
    settled = minimum('Thank you.', summary_due_at=None)
    assert home_step.classify(settled) == 'noise', 'a final stand-in title is noise, not Processing'
    delivered = minimum('Thank you.', summary_completed_at=NOW.timestamp())
    assert home_step.classify(delivered) == 'ready'
    output = minimum('Thank you.', summary_output_present=True)
    assert home_step.classify(output) == 'ready'
    projected = home_titles.neutralize_minimum_title(
        row(
            started_at=NOW - timedelta(seconds=40),
            finished_at=NOW,
            transcript_segments=[{'text': 'Thank you.'}],
            structured={'title': 'Thank you.', 'overview': 'A short thanks.'},
        )
    )
    assert projected['structured']['title_provenance'] == 'server_minimum'
    assert home_step.classify(projected) == 'noise'
    assert home_step.classify(dict(projected, summary_output_present=True)) == 'ready'


@pytest.mark.parametrize(
    'title,seconds',
    [('Yeah.', 0), ("We didn't Know.", 28 * 60), ('Recording · 3:37 PM', 58), ('Recording · 9:21 AM', 222)],
)
def test_davids_settled_junk_rows_are_noise(title, seconds):
    """2026-11-06 screenshots: after the drain these rows owe nothing, so they leave Home."""
    start = NOW - timedelta(hours=20)
    data = minimum(title, started_at=start, finished_at=start + timedelta(seconds=seconds), summary_due_at=None)
    assert home_step.classify(home_titles.neutralize_minimum_title(data)) == 'noise'


EMPTY_REASONS = sorted(EMPTY_BLOCKED_REASONS)


def empty_block(**updates):
    """A completed row with a terminal empty-output block and no summary body."""
    updates.setdefault('summary_blocked_reason', 'empty_output_exhausted')
    return row(structured={'title': 'Recording · 9:38 AM', 'overview': '', 'sections': []}, **updates)


@pytest.mark.parametrize('provenance', [None, 'server_minimum', 'llm', 'generated'])
def test_empty_blocked_stand_in_is_noise_whatever_title_provenance(provenance):
    for reason in EMPTY_REASONS:
        data = empty_block(summary_blocked_reason=reason)
        if provenance is not None:
            data['structured']['title_provenance'] = provenance
        assert home_step.classify(data) == 'noise'


@pytest.mark.parametrize('reason', EMPTY_REASONS)
@pytest.mark.parametrize(
    'structured',
    [
        {'title': 'Recording · 9:38 AM', 'overview': 'Actual notes.', 'sections': []},
        {
            'title': 'Recording · 9:38 AM',
            'overview': ' ',
            'sections': [{'heading': 'Notes', 'body_markdown': 'Actual notes.'}],
        },
    ],
)
def test_empty_block_with_summary_output_is_not_noise(structured, reason):
    assert home_step.classify(row(structured=structured, summary_blocked_reason=reason)) == 'ready'


@pytest.mark.parametrize('reason', EMPTY_REASONS)
@pytest.mark.parametrize('receipt', [{'summary_output_present': True}, {'summary_completed_at': NOW.timestamp()}])
def test_empty_block_with_banked_receipt_is_not_noise(receipt, reason):
    """A stale terminal reason must not hide a row whose summary already landed."""
    assert home_step.classify(empty_block(summary_blocked_reason=reason, **receipt)) == 'ready'


@pytest.mark.parametrize('reason', EMPTY_REASONS)
def test_empty_block_with_open_debt_is_not_noise(reason):
    """A live summary_due_at outranks a stale terminal reason."""
    provisional = minimum('Recording · 9:38 AM', summary_blocked_reason=reason)
    assert home_step.classify(provisional) == 'writing_notes'
    unprovenanced = empty_block(summary_blocked_reason=reason, summary_due_at=NOW.timestamp())
    assert home_step.classify(unprovenanced) == 'ready'


@pytest.mark.parametrize('reason', EMPTY_REASONS)
def test_late_revision_reopen_returns_to_writing_notes_or_ready(reason):
    """Clearing the reason on a re-arm must move the row back out of noise."""
    blocked = minimum('Recording · 9:38 AM', summary_blocked_reason=reason, summary_due_at=None)
    assert home_step.classify(blocked) == 'noise'
    reopened = dict(blocked, summary_blocked_reason=None, summary_due_at=NOW.timestamp())
    assert home_step.classify(reopened) == 'writing_notes'
    delivered = dict(blocked, summary_blocked_reason=None, summary_output_present=True)
    assert home_step.classify(delivered) == 'ready'


@pytest.mark.parametrize('reason', EMPTY_REASONS)
@pytest.mark.parametrize(
    'curation',
    [{'user_title': 'Mine'}, {'starred': True}, {'folder_user_set': True}, {'has_photos': True}],
)
def test_curated_row_outranks_empty_output_block(curation, reason):
    assert home_step.classify(empty_block(summary_blocked_reason=reason, **curation)) == 'ready'


@pytest.mark.parametrize('reason', EMPTY_REASONS)
@pytest.mark.parametrize('provenance,expected', [(None, 'ready'), ('server_minimum', 'noise')])
def test_empty_output_noise_kill_switch_restores_legacy_classification(monkeypatch, provenance, expected, reason):
    monkeypatch.setenv('HOME_EMPTY_OUTPUT_NOISE', 'false')
    data = empty_block(summary_blocked_reason=reason)
    data['structured']['title_provenance'] = provenance
    assert home_step.classify(data) == expected


@pytest.mark.parametrize('reason', EMPTY_REASONS)
def test_summary_output_stays_visible_with_kill_switch_off(monkeypatch, reason):
    monkeypatch.setenv('HOME_EMPTY_OUTPUT_NOISE', 'false')
    data = row(
        structured={'title': 'Recording · 9:38 AM', 'overview': 'Actual notes.', 'sections': []},
        summary_blocked_reason=reason,
    )
    assert home_step.classify(data) == 'ready'


@pytest.mark.parametrize('value', ['off', 'false', '0', 'no'])
def test_kill_switch_omits_the_field(monkeypatch, value):
    monkeypatch.setenv('HOME_STEP_PROJECTION', value)
    assert 'home_step' not in home_step.project(minimum())


def test_wire_carries_home_step_only_when_set():
    with_step = Conversation.model_validate(home_step.project(minimum()) | {'id': 'a'}).model_dump(mode='json')
    assert with_step['home_step'] == 'writing_notes'
    without = Conversation.model_validate(minimum() | {'id': 'a'}).model_dump(mode='json')
    assert 'home_step' not in without


def test_neutral_title_uses_the_users_zone_and_falls_back_to_utc():
    start = datetime(2026, 11, 5, 9, 38, tzinfo=timezone.utc)
    data = minimum('Yeah.', started_at=start, finished_at=start + timedelta(seconds=30))
    local = home_titles.neutralize_minimum_title(data, tz_name_provider=lambda: 'Asia/Ho_Chi_Minh')
    assert local['structured']['title'] == 'Recording · 4:38 PM'
    assert home_titles.neutralize_minimum_title(data)['structured']['title'] == 'Recording · 9:38 AM'

    def broken():
        raise RuntimeError('firestore down')

    assert home_titles.neutralize_minimum_title(data, tz_name_provider=broken)['structured']['title'] == (
        'Recording · 9:38 AM'
    )


def test_summary_owed_echo_titles_are_neutral_whatever_their_length():
    start = NOW - timedelta(hours=5)
    data = minimum(
        'Mm-hmm.', started_at=start, finished_at=start + timedelta(minutes=4), summary_due_at=NOW.timestamp()
    )
    assert home_titles.neutralize_minimum_title(data)['structured']['title'].startswith('Recording · ')
    settled = dict(data, summary_completed_at=NOW.timestamp())
    assert home_titles.neutralize_minimum_title(settled)['structured']['title'] == 'Mm-hmm.'


@pytest.mark.parametrize('status', ['processing', 'merging'])
@pytest.mark.parametrize('title', ['', 'Notes have a title'])
@pytest.mark.parametrize('age_hours', [5, 7])
def test_processing_wait_is_bounded(status, title, age_hours):
    data = row(
        status=status,
        structured={'title': title},
        finished_at=NOW - timedelta(hours=age_hours),
        # Both are renewed during healthy processing and must not reset the bound.
        processing_admitted_at=NOW,
        updated_at=NOW,
    )
    before = dict(data)
    expected = 'failed' if age_hours == 7 else ('writing_notes' if title else 'transcribing')
    assert home_step.project(data)['home_step'] == expected
    assert data == before


@pytest.mark.parametrize('status', ['processing', 'merging'])
@pytest.mark.parametrize('field', ['finished_at', 'created_at'])
@pytest.mark.parametrize('title', ['', 'Notes have a title'])
@pytest.mark.parametrize('offset_microseconds', [-1, 0, 1])
def test_processing_age_limit_exact_boundary(monkeypatch, status, field, title, offset_microseconds):
    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 11, 7, 12, tzinfo=timezone.utc)

    monkeypatch.setattr(home_step, 'datetime', FrozenDatetime)
    monkeypatch.setenv('HOME_STEP_PROJECTION', 'on')
    monkeypatch.setenv('HOME_PROCESSING_MAX_AGE_SECONDS', '21600')
    data = row(status=status, structured={'title': title}, finished_at=None, created_at=None)
    data[field] = FrozenDatetime.now() - timedelta(hours=6, microseconds=offset_microseconds)
    before = dict(data)
    expected = 'failed' if offset_microseconds >= 0 else ('writing_notes' if title else 'transcribing')
    metric = home_step.PROCESSING_AGE_TOTAL.labels(reason=home_step.HomeProcessingAgeReason.EXPIRED)
    counted = metric._value.get()
    assert home_step.project(data)['home_step'] == expected
    assert metric._value.get() == counted + (offset_microseconds >= 0)
    assert data == before


@pytest.mark.parametrize('raw', ['', 'bad', '0', '-1', '1.5'])
def test_invalid_processing_limit_uses_default_and_counts(monkeypatch, raw):
    monkeypatch.setenv('HOME_PROCESSING_MAX_AGE_SECONDS', raw)
    metric = home_step.PROCESSING_AGE_TOTAL.labels(reason=home_step.HomeProcessingAgeReason.INVALID_CONFIG)
    before = metric._value.get()
    assert home_step.classify(row(status='processing', finished_at=NOW - timedelta(hours=5))) == 'writing_notes'
    assert home_step.classify(row(status='processing', finished_at=NOW - timedelta(hours=7))) == 'failed'
    assert metric._value.get() == before + 2


def test_processing_limit_is_read_at_call_time(monkeypatch):
    data = row(status='processing', finished_at=NOW - timedelta(hours=1))
    monkeypatch.setenv('HOME_PROCESSING_MAX_AGE_SECONDS', '7200')
    assert home_step.classify(data) == 'writing_notes'
    monkeypatch.setenv('HOME_PROCESSING_MAX_AGE_SECONDS', '1800')
    assert home_step.classify(data) == 'failed'


@pytest.mark.parametrize('finished', [None, 'bad', 0])
def test_processing_falls_back_to_created_at(finished):
    assert (
        home_step.classify(row(status='processing', finished_at=finished, created_at=NOW - timedelta(hours=7)))
        == 'failed'
    )


def test_recent_capture_end_wins_over_old_recording_start_and_creation():
    assert (
        home_step.classify(
            row(status='processing', started_at=NOW - timedelta(days=1), created_at=NOW - timedelta(days=1))
        )
        == 'writing_notes'
    )


@pytest.mark.parametrize('waited,expected', [(timedelta(minutes=5), 'transcribing'), (timedelta(hours=7), 'failed')])
def test_an_old_recording_waits_from_its_upload_not_its_capture(waited, expected):
    # Go Batch stores the row when a phone hands over audio it recorded offline days ago.
    data = row(
        status='processing',
        structured={'title': '', 'title_provenance': 'server_minimum'},
        created_at=NOW - timedelta(days=2),
        finished_at=NOW - timedelta(days=2),
        arrival_at=NOW - waited,
    )
    assert home_step.classify(data) == expected


def test_an_early_arrival_never_shortens_the_wait():
    data = row(status='processing', finished_at=NOW - timedelta(hours=1), arrival_at=NOW - timedelta(hours=9))
    assert home_step.classify(data) == 'writing_notes'


@pytest.mark.parametrize(
    'began,expected',
    [
        (NOW - timedelta(minutes=5), 'writing_notes'),
        ((NOW - timedelta(minutes=5)).replace(tzinfo=None), 'writing_notes'),
        (NOW - timedelta(hours=7), 'failed'),
        # Older servers write none, and a settled pass clears it: the capture and arrival decide.
        (None, 'failed'),
        ('bad', 'failed'),
    ],
)
def test_a_later_pass_on_an_old_row_waits_from_when_it_began(began, expected):
    data = row(
        status='processing',
        finished_at=NOW - timedelta(hours=14),
        arrival_at=NOW - timedelta(hours=13),
        v3_process_started_at=began,
    )
    assert home_step.classify(data) == expected


def test_a_pass_that_began_before_the_last_speech_never_shortens_the_wait():
    data = row(
        status='processing', finished_at=NOW - timedelta(hours=1), v3_process_started_at=NOW - timedelta(hours=9)
    )
    assert home_step.classify(data) == 'writing_notes'


def test_the_start_of_a_pass_alone_is_not_a_clock():
    # Like arrival_at: without a capture time the age stays unknown, in Python and in Go.
    data = row(finished_at=None, created_at=None, v3_process_started_at=NOW - timedelta(hours=9))
    assert home_step.processing_anchor(data) is None


@pytest.mark.parametrize('title,expected', [('', 'transcribing'), ('Notes title', 'writing_notes')])
def test_unknown_processing_age_is_unchanged_and_counted(title, expected):
    data = row(status='processing', structured={'title': title}, finished_at='bad', created_at=None)
    metric = home_step.PROCESSING_AGE_TOTAL.labels(reason=home_step.HomeProcessingAgeReason.MISSING_TIMESTAMP)
    before = metric._value.get()
    assert home_step.classify(data) == expected
    assert metric._value.get() == before + 1


@pytest.mark.parametrize('field', ['finished_at', 'created_at'])
def test_naive_processing_clock_is_utc(field):
    data = row(status='merging', finished_at=None, created_at=None)
    data[field] = (NOW - timedelta(hours=7)).replace(tzinfo=None)
    assert home_step.classify(data) == 'failed'


@pytest.mark.parametrize(
    'curation',
    [{'user_title': 'Mine'}, {'starred': True}, {'folder_user_set': True}, {'has_photos': True}, {'photos': [{}]}],
)
def test_curation_preserves_completed_rows_but_cannot_extend_processing(curation):
    data = minimum(finished_at=NOW - timedelta(hours=7), summary_blocked_reason='content_below_floor', **curation)
    assert home_step.classify(data) == 'ready'
    assert home_step.classify(dict(data, status='processing')) == 'failed'


def test_processing_kill_switch_omits_field_and_does_not_count(monkeypatch):
    monkeypatch.setenv('HOME_STEP_PROJECTION', 'off')
    monkeypatch.setenv('HOME_PROCESSING_MAX_AGE_SECONDS', 'bad')
    metric = home_step.PROCESSING_AGE_TOTAL.labels(reason=home_step.HomeProcessingAgeReason.INVALID_CONFIG)
    before = metric._value.get()
    assert 'home_step' not in home_step.project(row(status='processing', finished_at=NOW - timedelta(days=1)))
    assert metric._value.get() == before


def test_terminal_batch_row_still_fails():
    empty = row(status='failed', structured={'title': '', 'overview': ''}, finished_at=NOW)
    assert home_step.classify(empty) == 'failed'


@pytest.fixture(scope='module')
def prepared_conversation_fields():
    from database.home_feed import CONVERSATION_FIELDS

    return CONVERSATION_FIELDS


@pytest.mark.parametrize('title', ['', 'Discussion notes'])
def test_feed_read_of_a_projected_batch_row_owing_notes_is_writing_notes(title, prepared_conversation_fields):
    """The feed classifies the field-masked read, so the row-level stand-in marker must be loaded."""
    projected = row(
        structured={'title': title, 'overview': ''},
        record_lane_owner='batch_live_v1',
        record_projection_revision=1,
        record_audio_closed=True,
        summary_title_provenance='server_minimum',
        summary_due_at=NOW.timestamp(),
        transcript_segments=[{'text': 'we closed the round', 'start': 0, 'end': 3}],
    )
    read = {key: value for key, value in projected.items() if key in prepared_conversation_fields}
    assert home_step.classify(read) == 'writing_notes'


def test_past_age_gate_projection_stamp_stays_on_home_through_the_feed_mask(prepared_conversation_fields):
    """A late batch transcript past the repair age gate gets the row marker but no debt."""
    from utils.conversations import summary_delivery

    old = NOW - timedelta(days=4)
    projected = row(
        created_at=old,
        started_at=old,
        finished_at=old + timedelta(minutes=20),
        structured={'title': '', 'overview': ''},
        record_lane_owner='batch_live_v1',
        record_projection_revision=1,
        record_audio_closed=True,
        data_protection_level='enhanced',
        transcript_segments=[{'text': 'we closed the round', 'start': 0, 'end': 3}],
    )
    assert summary_delivery.stamp_projection_debt(projected, now=NOW.timestamp()) is False
    assert projected['summary_title_provenance'] == 'server_minimum'
    assert 'summary_due_at' not in projected
    read = {key: value for key, value in projected.items() if key in prepared_conversation_fields}
    # The feed, slim list and full-row list reads agree: a finished card, never hidden as noise.
    assert home_step.classify(read) == home_step.classify(projected) == 'ready'


def test_open_first_week_window_survives_the_feed_mask(monkeypatch, prepared_conversation_fields):
    """Masked Home reads must load the first-week exemption the repair window relies on."""
    monkeypatch.setenv('ENRICHMENT_MAX_AGE_HOURS', '72')
    monkeypatch.setenv('FIRST_WEEK_SUMMARY_GUARANTEE_ENABLED', 'true')
    old = NOW - timedelta(days=5)
    data = minimum(
        created_at=old,
        summary_first_pending_at=old.timestamp(),
        first_week_summary={'window_end_at': (NOW + timedelta(days=2)).timestamp()},
    )
    read = {key: value for key, value in data.items() if key in prepared_conversation_fields}
    assert home_step.classify(read) == home_step.classify(data) == 'writing_notes'


@pytest.mark.parametrize(
    'blocked, empty_noise',
    [('local_only', 'true'), ('blocked_byok', 'true'), ('empty_output_exhausted', 'false')],
)
def test_a_blocked_row_level_stand_in_stays_noise(monkeypatch, blocked, empty_noise):
    """Only an unblocked projection stamp becomes a finished card; a terminal block keeps its disposition."""
    monkeypatch.setenv('HOME_EMPTY_OUTPUT_NOISE', empty_noise)
    stamped = row(
        structured={'title': '', 'overview': ''},
        summary_title_provenance='server_minimum',
        summary_due_at=None,
        summary_blocked_reason=blocked,
    )
    assert home_step.classify(stamped) == 'noise'
    assert home_step.classify({**stamped, 'summary_blocked_reason': None}) == 'ready'


@pytest.mark.parametrize(
    "fields,hidden",
    [
        ({}, True),
        ({"transcript_segments": [{"text": " "}]}, True),
        ({"transcript_segments": [{"text": "hello"}]}, False),
        ({"structured": {"title": "Meeting"}}, False),
        ({"user_title": "My recording"}, False),
        ({"go_recording_state": "transcribing"}, False),
        ({"structured": {"title": "Discussion notes"}}, True),
        ({"structured": {"action_items": [{"description": "Call Ana"}]}}, False),
        ({"starred": True}, False),
        ({"has_photos": True}, False),
        ({"folder_user_set": True}, False),
    ],
)
def test_legacy_recording_visibility(fields, hidden):
    data = {"status": "completed", "record_lane_owner": "batch_live_v1", **fields}
    assert home_titles.hidden_legacy_recording(data) is hidden


_PLACEHOLDER_AT = datetime.now(timezone.utc) - timedelta(hours=25)


def _expired_placeholder(**changes):
    return {
        'id': 'empty',
        'status': 'in_progress',
        'record_lane_owner': 'batch_live_v1',
        'has_content': False,
        'server_batch_audio_received': True,
        'created_at': _PLACEHOLDER_AT,
        'episode_transcription_pending_at': _PLACEHOLDER_AT,
        'episode_transcription_deadline_at': _PLACEHOLDER_AT + timedelta(hours=2),
        'transcript_segments': [],
        'structured': {'title': '', 'overview': ''},
        **changes,
    }


@pytest.mark.parametrize('owner', ['batch_live_v1', 'batch_sync_v1'])
def test_expired_legacy_placeholder_is_hidden_from_lists_and_settled_elsewhere(owner):
    from database.conversations import is_visible_conversation

    row = _expired_placeholder(record_lane_owner=owner)
    before = {**row, 'structured': dict(row['structured'])}
    assert not is_visible_conversation(row, presentation=True)
    assert home_step.classify(row) == 'noise'
    for wire in (home_step.project(row), home_titles.placeholder_title_wire(row)):
        assert (wire['status'], wire['home_step'], wire['structured']['title']) == ('completed', 'noise', 'No summary')
        assert wire['summary_retryable'] is False
    assert row == before


@pytest.mark.parametrize('state', ['open', 'sealed', 'transcribing', 'held', 'words_saved'])
@pytest.mark.parametrize('reads', ['true', 'false'])
def test_go_owned_in_progress_row_is_never_settled_as_a_legacy_placeholder(monkeypatch, state, reads):
    from database.conversations import is_visible_conversation

    monkeypatch.setenv('GO_RECORDING_STATE_READS', reads)
    row = _expired_placeholder(go_recording_state=state)
    assert not home_titles.expired_legacy_placeholder(row)
    assert is_visible_conversation(row, presentation=True)
    for wire in (home_step.project(row), home_titles.placeholder_title_wire(row)):
        assert wire['status'] == 'in_progress' and wire['structured'] == row['structured']


def test_legacy_placeholder_reads_every_field_its_rule_needs():
    used = {'go_recording_state', 'status', 'record_lane_owner', 'has_content', 'finalization_status'}
    used |= {'server_batch_audio_start', 'server_batch_audio_end', 'server_batch_audio_received'}
    used |= {'server_batch_audio_closed', 'summary_due_at'}
    used |= {f'{p}_transcription_{s}' for p in ('home', 'episode') for s in ('pending_at', 'deadline_at')}
    # List masks carry these three themselves, and leave out the transcript.
    used |= set(home_titles._LEGACY_WORK_FIELDS) - {'transcript_segments', 'deleted', 'discarded', 'sync_merged_into'}
    assert used <= set(home_titles.READ_FIELDS)
