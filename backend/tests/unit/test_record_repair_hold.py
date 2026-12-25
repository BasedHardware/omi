"""Exact membership and stale/missing configuration behavior for repair holds."""

import json

import pytest

from database import record_repair_hold as hold


PATH = 'users/synthetic/conversations/record'


def configure(monkeypatch, paths, *, revision='rev-1', payload_revision=None):
    monkeypatch.setenv('RECORD_REPAIR_HOLD_REVISION', revision)
    monkeypatch.setenv(
        'RECORD_REPAIR_HOLD_MANIFEST_JSON',
        json.dumps({'version': 1, 'revision': payload_revision or revision, 'paths': paths}),
    )


def test_membership_is_exact_and_disabled_by_default(monkeypatch):
    monkeypatch.delenv('RECORD_REPAIR_HOLD_REVISION', raising=False)
    monkeypatch.delenv('RECORD_REPAIR_HOLD_MANIFEST_JSON', raising=False)
    assert not hold.is_held('synthetic', 'record')

    configure(monkeypatch, [PATH])
    assert hold.is_held('synthetic', 'record')
    assert not hold.is_held('synthetic', 'other')
    assert not hold.is_held('other', 'record')


@pytest.mark.parametrize(
    'revision,paths',
    [
        ('', [PATH]),
        ('rev-1', []),
        ('rev-1', [PATH, PATH]),
        ('rev-1', ['users/synthetic/*']),
    ],
)
def test_invalid_membership_fails_closed(monkeypatch, revision, paths):
    configure(monkeypatch, paths, revision=revision)
    with pytest.raises(hold.InvalidRepairHoldConfiguration):
        hold.is_held('synthetic', 'record')


def test_missing_manifest_and_revision_mismatch_fail_closed(monkeypatch):
    monkeypatch.setenv('RECORD_REPAIR_HOLD_REVISION', 'rev-2')
    monkeypatch.delenv('RECORD_REPAIR_HOLD_MANIFEST_JSON', raising=False)
    with pytest.raises(hold.InvalidRepairHoldConfiguration):
        hold.is_held('synthetic', 'record')

    configure(monkeypatch, [PATH], revision='rev-2', payload_revision='rev-1')
    with pytest.raises(hold.InvalidRepairHoldConfiguration):
        hold.is_held('synthetic', 'record')
