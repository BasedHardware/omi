"""SCA-6964 F1: the pump guard's authoritative record gates the activation and its promotion.

Offline: these tests build the annotation the arming procedure writes and exercise the verifier
directly. Nothing here calls a cloud API.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from scripts import verify_projection_pump_guard as guard

SOURCE = '1a73773bb534' + '0' * 28
IMAGE = 'gcr.io/based-hardware/backend@sha256:' + 'a' * 64
PATTERN = '^backend-projection-pump-1a73773-[0-9]+-[0-9]+$'
NOW = datetime(2026, 12, 5, 10, 0, 0, tzinfo=timezone.utc)


def _stamp(value):
    return value.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _record(**overrides):
    record = {
        'schema': 1,
        'service': guard.SERVICE,
        'guard_id': 'cx1.pump-guard2v',
        'state': 'armed',
        'source': SOURCE,
        'image': IMAGE,
        'revision_pattern': PATTERN,
        'armed_at': _stamp(NOW - timedelta(hours=1)),
        'expires_at': _stamp(NOW + timedelta(hours=2)),
    }
    record.update(overrides)
    return record


def _service_document(record=None, *, name=guard.SERVICE, annotations=None):
    if annotations is None:
        annotations = {} if record is None else {guard.ANNOTATION: json.dumps(record)}
    return {'metadata': {'name': name, 'annotations': annotations}}


def _verify(document=None, **overrides):
    arguments = dict(
        guard_id='cx1.pump-guard2v',
        revision_pattern=PATTERN,
        source=SOURCE,
        image=IMAGE,
        now=NOW,
    )
    arguments.update(overrides)
    return guard.verify(document if document is not None else _service_document(_record()), **arguments)


def test_an_armed_record_for_this_binding_verifies_and_returns_its_digest():
    record = _record()
    digest = _verify()
    assert digest == guard.record_sha256(record)
    # Key order and JSON spacing are not part of the record's identity.
    reordered = _service_document({key: record[key] for key in reversed(list(record))})
    assert _verify(reordered) == digest


def test_a_missing_annotation_fails_closed():
    with pytest.raises(guard.GuardRecordError, match='no .*pump-guard'):
        _verify(_service_document(annotations={}))


def test_a_non_json_annotation_fails_closed():
    with pytest.raises(guard.GuardRecordError, match='not valid JSON'):
        _verify(_service_document(annotations={guard.ANNOTATION: 'not json'}))


def test_a_record_read_from_another_service_fails_closed():
    with pytest.raises(guard.GuardRecordError, match='is read from backend-projection-pump'):
        _verify(_service_document(_record(), name='backend-integration'))


@pytest.mark.parametrize(
    ('record', 'match'),
    [
        ({'state': 'tripped'}, 'not armed'),
        ({'state': 'disarmed'}, 'not armed'),
        ({'state': 'unknown'}, 'state must be one of'),
        ({'schema': 2}, 'schema must be 1'),
        ({'service': 'backend-integration'}, 'not bound to backend-projection-pump'),
        ({'guard_id': 'cx1.pump-guard2w'}, 'armed guard is'),
        (
            {'source': '9' * 40, 'revision_pattern': '^backend-projection-pump-9999999-[0-9]+-[0-9]+$'},
            'source does not match',
        ),
        ({'image': 'gcr.io/based-hardware/backend@sha256:' + 'c' * 64}, 'image does not match'),
        ({'revision_pattern': '^backend-projection-pump-9efb42f-[0-9]+-[0-9]+$'}, 'not the canonical'),
    ],
)
def test_a_tripped_replaced_or_mismatched_record_fails_closed(record, match):
    with pytest.raises(guard.GuardRecordError, match=match):
        _verify(_service_document(_record(**record)))


@pytest.mark.parametrize(
    ('record', 'match'),
    [
        (
            {
                'armed_at': _stamp(NOW - timedelta(hours=3)),
                'expires_at': _stamp(NOW - timedelta(hours=1)),
            },
            'expired',
        ),
        (
            {
                'armed_at': _stamp(NOW + timedelta(minutes=5)),
                'expires_at': _stamp(NOW + timedelta(hours=1)),
            },
            'armed_at is in the future',
        ),
        (
            {
                'armed_at': _stamp(NOW),
                'expires_at': _stamp(NOW),
            },
            'is not after armed_at',
        ),
        ({'expires_at': _stamp(NOW + timedelta(hours=25))}, 'window exceeds'),
        ({'armed_at': '2026-12-05 09:00:00'}, 'not an RFC3339 UTC timestamp'),
    ],
)
def test_a_stale_or_unbounded_arming_window_fails_closed(record, match):
    with pytest.raises(guard.GuardRecordError, match=match):
        _verify(_service_document(_record(**record)))


def test_the_promoted_revision_must_satisfy_the_armed_predicate():
    assert _verify(revision='backend-projection-pump-1a73773-47480000000-1')
    with pytest.raises(guard.GuardRecordError, match='does not satisfy the armed guard predicate'):
        _verify(revision='backend-projection-pump-1a73773-47480000000-1-base')


def test_promotion_requires_the_same_record_digest_prepare_bound():
    record = _record()
    digest = guard.record_sha256(record)
    assert _verify(expect_record_sha256=digest) == digest
    with pytest.raises(guard.GuardRecordError, match='changed since the activation was prepared'):
        _verify(expect_record_sha256='0' * 64)


def test_the_cli_writes_a_readback_and_fails_closed(tmp_path):
    service = tmp_path / 'service.json'
    output = tmp_path / 'readback.json'
    service.write_text(json.dumps(_service_document(_record())))
    argv = [
        'verify',
        '--service-json',
        str(service),
        '--guard-id',
        'cx1.pump-guard2v',
        '--revision-pattern',
        PATTERN,
        '--source',
        SOURCE,
        '--image',
        IMAGE,
        '--revision',
        'backend-projection-pump-1a73773-47480000000-1',
        '--now',
        _stamp(NOW),
        '--output',
        str(output),
    ]
    assert guard.main(argv) == 0
    readback = json.loads(output.read_text())
    assert readback['state'] == 'armed'
    assert readback['record_sha256'] == guard.record_sha256(_record())

    service.write_text(json.dumps(_service_document(_record(state='tripped'))))
    assert guard.main(argv) == 1
