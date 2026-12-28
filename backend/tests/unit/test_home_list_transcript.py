from datetime import datetime, timedelta, timezone
from hashlib import sha256

import pytest

from utils.home_feed import list_transcript


@pytest.mark.parametrize('value', [None, '0', '', 'invalid', '-1', '101', 'nan', 'inf'])
def test_disabled_percent_preserves_digest_admission(monkeypatch, value):
    if value is None:
        monkeypatch.delenv(list_transcript.PERCENT_ENV, raising=False)
    else:
        monkeypatch.setenv(list_transcript.PERCENT_ENV, value)
    monkeypatch.setenv(list_transcript.CERTIFIED_OWNERS_ENV, 'other, ' + sha256(b'user-0').hexdigest())
    assert list_transcript.owner_certified('user-0')
    assert not list_transcript.owner_certified('user-1')


def test_transcript_percent_expands_stable_owner_cohort(monkeypatch):
    monkeypatch.delenv(list_transcript.CERTIFIED_OWNERS_ENV, raising=False)
    # Fixed v1 buckets are 14.13 for user-1 and 69.81 for user-0.
    monkeypatch.setenv(list_transcript.PERCENT_ENV, '25')
    assert list_transcript.owner_certified('user-1')
    assert not list_transcript.owner_certified('user-0')

    monkeypatch.setenv(list_transcript.PERCENT_ENV, '100')
    assert list_transcript.owner_certified('user-1')
    assert list_transcript.owner_certified('user-0')


def test_a_card_that_names_a_deleted_line_is_read_whole():
    """Only the stored lines tell whether the line is still there, and a compact row carries none."""
    start = datetime(2026, 12, 1, tzinfo=timezone.utc)
    end = start + timedelta(minutes=5)
    row = dict(
        home_source_version='v',
        visibility='private',
        status='completed',
        started_at=start,
        finished_at=end,
        recorded_start=start,
        recorded_end=end,
        structured=dict(title='A title', overview='A summary', title_provenance='user'),
        transcript_segments=[dict(id='a', text='words', start=0, end=1, is_user=True, speaker='SPEAKER_00')],
        summary_completed_at=end,
    )
    row[list_transcript.FIELD] = list_transcript.stamp('u', row['transcript_segments'], preview_needed=True)
    row[list_transcript.SOURCE_VERSION] = 'v'
    assert list_transcript.evidence('u', row) is not None
    assert list_transcript.evidence('u', {**row, 'v3_beside_unmarked': [dict(ids=['a'])]}) is None
