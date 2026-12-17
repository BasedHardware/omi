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
