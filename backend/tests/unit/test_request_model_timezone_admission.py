"""Request-model regressions for timezone admission (#21220).

The two request models that carry a device timezone are validated in-process,
not just at the route: ``SyncUserTimeZoneRequest`` (``PUT /v1/users/time-zone``)
and ``SaveFcmTokenRequest`` (``POST /v1/users/fcm-token``). Both must admit only
zones the daily-summary scheduler can actually serve.

Admission is measured against ``pytz`` — the scheduler/reader authority
(``pytz.all_timezones``, ``pytz.timezone``) — not ``zoneinfo.ZoneInfo``, which
reads the host tz database. A zone the host knows and the pinned ``pytz`` does not
used to be stored and then never selected, so the owner silently never received a
recap. ``America/Omiville`` stands in for such a zone: no release will ever add it.

Failure class: FC-accepted-input-unschedulable-by-downstream-reader.
"""

import zoneinfo

import pytz
import pytest
from pydantic import ValidationError

from models.other import SaveFcmTokenRequest, SyncUserTimeZoneRequest

# Zones the pinned pytz accepts; the scheduler can select these.
SCHEDULABLE = [
    'UTC',
    'America/New_York',
    'Europe/London',
    'Asia/Jakarta',
    'Australia/Lord_Howe',  # sub-hour offset: exercises the grouped-by-hour query
]

# America/Omiville is made up: a well-formed name the pinned pytz does not know.
UNSCHEDULABLE = [
    'Not/AZone',
    'InvalidZone',
    '',
    '   ',
    '\t',
    'America/Omiville',
    'Factory',
    'localtime',
]


def _build(model, **kwargs):
    if model is SaveFcmTokenRequest:
        return model(fcm_token='token-abc', **kwargs)
    return model(**kwargs)


@pytest.mark.parametrize('model', [SyncUserTimeZoneRequest, SaveFcmTokenRequest])
@pytest.mark.parametrize('zone', SCHEDULABLE)
def test_schedulable_zone_is_admitted(model, zone):
    assert _build(model, time_zone=zone).time_zone == zone


@pytest.mark.parametrize('model', [SyncUserTimeZoneRequest, SaveFcmTokenRequest])
@pytest.mark.parametrize('zone', UNSCHEDULABLE)
def test_unschedulable_zone_is_rejected(model, zone):
    with pytest.raises(ValidationError):
        _build(model, time_zone=zone)


@pytest.mark.parametrize('model', [SyncUserTimeZoneRequest, SaveFcmTokenRequest])
def test_surrounding_whitespace_is_trimmed_not_rejected(model):
    """Clients pad the header/body value; the trimmed zone is what gets stored."""
    assert _build(model, time_zone='  America/New_York\n').time_zone == 'America/New_York'
    assert _build(model, time_zone='\tUTC ').time_zone == 'UTC'


@pytest.mark.parametrize('model', [SyncUserTimeZoneRequest, SaveFcmTokenRequest])
def test_empty_string_and_whitespace_only_are_rejected(model):
    with pytest.raises(ValidationError):
        _build(model, time_zone='')
    with pytest.raises(ValidationError):
        _build(model, time_zone=' ' * 8)


@pytest.mark.parametrize('model', [SyncUserTimeZoneRequest, SaveFcmTokenRequest])
def test_rejection_message_names_the_schedulable_contract(model):
    """The 422 detail has to tell the client the zone is unusable, not just invalid."""
    with pytest.raises(ValidationError) as exc:
        _build(model, time_zone='America/Omiville')
    assert 'schedulable IANA timezone' in str(exc.value)

    with pytest.raises(ValidationError) as exc:
        _build(model, time_zone='   ')
    assert 'non-empty IANA timezone' in str(exc.value)


@pytest.mark.parametrize('model', [SyncUserTimeZoneRequest, SaveFcmTokenRequest])
def test_zone_only_the_host_knows_is_rejected(model, tmp_path):
    """The host's zone files are not the authority: ZoneInfo loads this zone, the scheduler cannot."""
    zone_file = tmp_path / 'America' / 'Omiville'
    zone_file.parent.mkdir()
    with pytz.open_resource('America/Winnipeg') as rules:
        zone_file.write_bytes(rules.read())
    zoneinfo.reset_tzpath([str(tmp_path)])
    try:
        assert zoneinfo.ZoneInfo('America/Omiville').key == 'America/Omiville'
        with pytest.raises(ValidationError):
            _build(model, time_zone='America/Omiville')
    finally:
        zoneinfo.reset_tzpath()
        zoneinfo.ZoneInfo.clear_cache()


def test_fcm_token_field_is_still_required_and_untouched_by_validation():
    assert SaveFcmTokenRequest(fcm_token='token-abc', time_zone='UTC').fcm_token == 'token-abc'
    with pytest.raises(ValidationError):
        SaveFcmTokenRequest(time_zone='UTC')
