"""Maintenance notice payload validation for telemetry parity."""

import json

import pytest

from utils import maintenance_notice

_FULL = json.dumps(
    {
        'id': 'maintenance-2026-12-12',
        'title': 'Scheduled maintenance Saturday Dec 12, 3–5 AM ET',
        'body': 'Back soon.',
        'show_until': '2026-12-13T10:00:00Z',
    }
)


def test_payload_replaces_the_default_notice():
    notice = maintenance_notice.parse_notice(_FULL)
    assert notice.id == 'maintenance-2026-12-12'
    assert notice.title == 'Scheduled maintenance Saturday Dec 12, 3–5 AM ET'
    assert notice.body == 'Back soon.'
    assert notice.cta_url == 'https://help.omi.me'


@pytest.mark.parametrize(
    'payload',
    [
        'not json',
        '[]',
        _FULL.replace('"Back soon."', '""'),
        _FULL.replace('2026-12-13T10:00:00Z', '2026-12-13T10:00:00'),
        _FULL[:-1] + ', "cta_url": "http://example.com"}',
        # A moved notice must not inherit the shipped stop time.
        '{"id": "maintenance-2026-12-12", "title": "Dec 12", "body": "Back soon."}',
    ],
)
def test_malformed_payload_is_rejected(payload):
    with pytest.raises(maintenance_notice.InvalidNoticePayload):
        maintenance_notice.parse_notice(payload)
