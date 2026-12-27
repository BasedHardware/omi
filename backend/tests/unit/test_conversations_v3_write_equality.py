"""Pin typed equality and the protected storage representations a projection may skip."""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
from unittest.mock import patch
from uuid import uuid4
import zlib

import pytest
import yaml
from google.api_core.datetime_helpers import DatetimeWithNanoseconds
from google.cloud import firestore

from scripts.check_prometheus_gmp_keep import effective_rules
from config.conversations_v3 import skip_unchanged_writes_enabled
from database import conversations_v3_write_equality as equality
from database import firestore_write_equality
from utils.conversations import speaker_grouping_storage as grouping
from utils.conversations.v3 import metrics
from utils.encryption import encrypt
from utils.home_feed.projection import SCHEMA, reveal_display


@pytest.mark.parametrize(
    ('before', 'after', 'equal'),
    [
        ({'a': 1, 'b': [2.0]}, {'b': [2.0], 'a': 1}, True),
        (True, 1, False),
        (1, 1.0, False),
        (-0.0, 0.0, False),
        (float('nan'), float('nan'), True),
        ([1, 2], [2, 1], False),
        (
            datetime(2026, 11, 25, tzinfo=timezone.utc),
            datetime(2026, 11, 24, 19, tzinfo=timezone(-timedelta(hours=5))),
            True,
        ),
        (
            DatetimeWithNanoseconds(2026, 11, 25, tzinfo=timezone.utc, nanosecond=1001),
            datetime(2026, 11, 25, tzinfo=timezone.utc, microsecond=1),
            False,
        ),
        (firestore.SERVER_TIMESTAMP, firestore.SERVER_TIMESTAMP, False),
        ({'a': firestore.DELETE_FIELD}, {'a': firestore.DELETE_FIELD}, False),
    ],
)
def test_storage_value_equality(before, after, equal):
    assert equality.same_value(before, after) is equal


@pytest.mark.parametrize(
    ('left', 'right'),
    [(1, True), (-0.0, 0.0), (2**64, 2**64), (float('nan'), float('nan')), ('\ud800', '\ud800')],
)
def test_compressed_nested_transcript_uses_firestore_literal_semantics(left, right):
    def transcript(value):
        return [{'text': 'line', 'extra': {'nested': [value]}}]

    def blob(value):
        return zlib.compress(json.dumps(transcript(value)).encode())

    assert equality._same_transcript('synthetic', blob(left), blob(right)) == equality.same_value(
        transcript(left), transcript(right)
    )


def test_missing_fields_and_transforms_are_not_equal_patches():
    assert not equality.same_patch({}, {'a': None})
    assert not equality.same_patch({}, {'a': firestore.DELETE_FIELD})
    assert not equality.same_patch({'a': None}, {'a': firestore.SERVER_TIMESTAMP})
    assert equality.same_patch({'a': None, 'other': 12}, {'a': None})
    assert not equality.same_patch({'a.b': 1, 'a': {'b': 2}}, {'a.b': 1})


@pytest.mark.parametrize('level', ['standard', 'enhanced'])
def test_projected_storage_compares_protected_content_without_losing_real_changes(level):
    uid = 'synthetic'

    def row(display, speaker=1):
        compressed = zlib.compress(json.dumps([{'speaker': speaker, 'text': 'hi'}]).encode())
        return {
            'data_protection_level': level,
            'transcript_segments_compressed': True,
            'transcript_segments': encrypt(compressed.hex(), uid) if level == 'enhanced' else compressed,
            'structured': {'title': 'Hi'},
            'home_display': encrypt(json.dumps({**json.loads(display), 'schema': SCHEMA}), uid),
            'home_display_version': uuid4().hex,
        }

    before = {**row('{"a":1,"b":2}'), 'home_source_version': uuid4().hex, 'home_content_invalidated': False}
    after = row('{"b":2,"a":1}')
    assert equality.same_conversation(uid, before, after)
    assert not equality.same_conversation(uid, before, row('{"b":2,"a":1}', speaker=2))
    assert not equality.same_conversation(uid, before, row('{"b":3,"a":1}'))
    assert not equality.same_conversation(uid, {**before, 'home_content_invalidated': True}, after)
    # The planner can carry both commit stamps from its prior row. A real write
    # still resets an inherited invalidation bit once structured content exists.
    invalidated = {**before, 'home_content_invalidated': True}
    assert not equality.same_conversation(uid, invalidated, invalidated)
    assert not equality.same_conversation(uid, {**before, 'obsolete': None}, after)
    assert not equality.same_conversation(uid, before, {**after, 'data_protection_level': 'private'})
    assert not equality.same_conversation(uid, before, {**after, 'transcript_segments': {'path': 'different-pointer'}})


def test_compact_list_evidence_skips_when_only_the_ciphertext_changes():
    uid = 'synthetic'
    payload = {'schema': SCHEMA, 'has_owner_speech': True, 'preview_prefix': None, 'duration_seconds': 4}

    def sealed(body):
        return encrypt(json.dumps(body, ensure_ascii=False, separators=(',', ':')), uid)

    stored = {
        'status': 'completed',
        'home_list_transcript': sealed(payload),
        'home_list_transcript_source_version': uuid4().hex,
        'home_source_version': uuid4().hex,
    }
    planned = {'status': 'completed', 'home_list_transcript': sealed(payload)}
    assert equality.same_conversation(uid, stored, planned)
    changed = {**payload, 'duration_seconds': 5}
    assert not equality.same_conversation(uid, stored, {'status': 'completed', 'home_list_transcript': sealed(changed)})
    assert not equality.same_conversation(uid, stored, {'status': 'completed'})


def test_sync_scrape_keeps_projection_histograms():
    config = yaml.safe_load((Path(__file__).parents[2] / 'deploy/cloud_run_gmp_sync.yaml').read_text())
    relabeling = effective_rules(config['spec']['endpoints'][0]['metricRelabeling'])
    for metric in ('omi_conversations_v3_projection_rows', 'omi_conversations_v3_reconcile_billed_writes'):
        for suffix in ('bucket', 'count', 'sum'):
            assert any(
                rule['action'] == 'keep' and re.fullmatch(rule['regex'], f'{metric}_{suffix}') for rule in relabeling
            )
    for counter in ('equality_unavailable', 'reconcile_probe_missing'):
        assert any(
            rule['action'] == 'keep' and re.fullmatch(rule['regex'], f'omi_conversations_v3_{counter}_total')
            for rule in relabeling
        )


@pytest.mark.parametrize('value', ['off', 'false', 'no', '0'])
def test_write_elision_uses_standard_kill_switch_values(monkeypatch, value):
    monkeypatch.setenv('CONVERSATIONS_V3_SKIP_UNCHANGED_WRITES', value)
    assert not skip_unchanged_writes_enabled()


def test_home_display_must_be_servable_even_when_the_stored_field_matches():
    uid = 'synthetic'
    display = {'schema': SCHEMA, 'title': 'same'}
    planned = {'home_display': encrypt(json.dumps(display), uid)}
    oversized = encrypt(' ' * 7000 + json.dumps(display), uid)

    assert reveal_display(uid, planned['home_display']) == display
    assert reveal_display(uid, oversized) is None
    stored = {'home_display': oversized}
    assert not equality.same_conversation(uid, stored, planned)
    assert not equality.same_conversation(uid, stored, stored)


def test_home_reader_serves_legacy_plaintext_that_reconcile_must_rewrite():
    uid = 'synthetic'
    display = {'schema': SCHEMA, 'title': 'same'}
    plaintext = json.dumps(display)
    ciphertext = encrypt(plaintext, uid)
    assert reveal_display(uid, plaintext) == reveal_display(uid, ciphertext) == display
    assert not equality.same_conversation(uid, {'home_display': plaintext}, {'home_display': ciphertext})


@pytest.mark.parametrize(
    ('stored_id', 'pad', 'equal'), [(2, 0, True), (3, 0, False), (2, grouping.MAX_ENCODED_BYTES, False)]
)
def test_transcript_sidecar_comparison_requires_serving_acceptance(stored_id, pad, equal):
    uid = 'synthetic'

    def row(speaker_id, padding=0):
        provider = {'id': speaker_id, 'scope': 'final:batch:unit-a', 'provider': 'parakeet', 'timing_store': 'batch'}
        payload = json.dumps({'id': 'seg', 'values': {'provider_speaker': provider}})
        sidecar = encrypt(' ' * padding + payload, uid)
        segment = {'id': 'seg', 'text': 'Same speech', grouping.FIELD: sidecar}
        assert grouping.reveal_segments([dict(segment)], uid) is (padding == 0)
        return {
            'transcript_segments': zlib.compress(json.dumps([segment]).encode('utf-8')),
            'transcript_segments_compressed': True,
        }

    stored, planned = row(stored_id, pad), row(2)
    assert stored['transcript_segments'] != planned['transcript_segments']
    assert equality.same_conversation(uid, stored, planned) is equal


def test_unavailable_codec_counts_writes_and_reports_the_fallback_once():
    before = metrics.EQUALITY_UNAVAILABLE._value.get()
    with (
        patch.object(equality, '_fallback_reported', False),
        patch.object(firestore_write_equality, 'encode_value', None),
        patch.object(equality, 'record_fallback') as fallback,
    ):
        assert not equality.same_value(1, 1)
        assert not equality.same_value(2, 2)
    assert metrics.EQUALITY_UNAVAILABLE._value.get() - before == 2
    fallback.assert_called_once()


def test_projection_histogram_observes_only_nonzero_outcomes():
    with patch.object(metrics.PROJECTION_ROWS, 'labels', wraps=metrics.PROJECTION_ROWS.labels) as labels:
        metrics.projection_writes('mark_pending', 1, 0)
        labels.assert_called_once_with('mark_pending', 'written')
        labels.reset_mock()
        metrics.projection_writes('mark_pending', 0, 1)
        labels.assert_called_once_with('mark_pending', 'skipped')


def test_reconcile_enabled_but_missing_write_probe_does_not_observe_zero():
    with (
        patch.object(metrics, 'probe_enabled', return_value=True),
        patch.object(metrics, 'probe_installed', return_value=False),
        patch.object(metrics.RECONCILE_PROBE_MISSING, 'inc') as missing,
        patch.object(metrics.RECONCILE_BILLED_WRITES, 'labels') as labels,
    ):
        with metrics.measure_reconcile_writes('builder'):
            pass
    missing.assert_called_once_with()
    labels.assert_not_called()


def _large_transcript(count, *, text='example planning ', sidecar=False):
    segments = [
        {
            'id': f's{i}',
            'text': text * 8,
            'speaker': 'SPEAKER_00',
            'speaker_id': 0,
            'is_user': False,
            'start': float(i),
            'end': i + 0.5,
            **({grouping.FIELD: 'sealed'} if sidecar and i == count - 1 else {}),
        }
        for i in range(count)
    ]
    return zlib.compress(json.dumps(segments).encode())


@pytest.mark.parametrize('level', ['standard', 'enhanced'])
def test_a_large_transcript_compares_in_bounded_memory(level):
    """A valid card far past public chat's inline 512 KiB (62,000 segments, ~16 MB decoded) compares equal to itself
    and unequal after a one-segment change, in bounded scratch space (review: +453 MiB peak when materialized)."""
    import tracemalloc

    count = 62_000 if level == 'standard' else 30_000  # enhanced: the encrypted field stays within the writer limit
    blob = _large_transcript(count)
    changed = _large_transcript(count, text='example planning!')
    assert len(zlib.decompress(blob)) > 7 * 1024 * 1024
    left, right = (blob, bytes(blob)) if level == 'standard' else (encrypt(blob.hex(), 'u'), encrypt(blob.hex(), 'u'))
    other = changed if level == 'standard' else encrypt(changed.hex(), 'u')
    tracemalloc.start()
    try:
        assert equality._same_transcript('u', left, right)  # pyright: ignore[reportPrivateUsage]
        assert not equality._same_transcript('u', left, other)  # pyright: ignore[reportPrivateUsage]
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    stored = len(left) if isinstance(left, bytes) else len(left.encode())
    assert peak < 3 * stored + 4 * 1024 * 1024, peak  # the stored fields and fixed chunks, never the decoded card


def test_a_transcript_field_past_the_writer_limit_is_never_equal():
    """The writer refuses a field past Firestore's per-field limit (its own sizing); equality never calls it equal."""
    import random

    from database.conversations_v3_row_codec import HARD_FIELD_LIMIT
    from utils.firestore_document_size import estimate_firestore_value_bytes

    def blob(size):
        return zlib.compress(json.dumps([{'id': 's0', 'text': random.Random(7).randbytes(size).hex()}]).encode())

    # Enhanced: compressed bytes within the limit, but the stored (encrypted) string past it (review: 1,203,529 B).
    enhanced = encrypt(blob(450_000).hex(), 'u')
    assert len(blob(450_000)) < HARD_FIELD_LIMIT
    for value in (blob(1_000_000), enhanced):
        assert estimate_firestore_value_bytes(value) > HARD_FIELD_LIMIT
        assert not equality._same_transcript('u', value, value)  # pyright: ignore[reportPrivateUsage]


def test_a_large_transcript_with_a_grouping_sidecar_still_writes():
    """Sidecar ciphertext differs per encode and needs serving validation: past the inline bound it writes, as before."""
    blob = _large_transcript(8_000, sidecar=True)
    assert len(zlib.decompress(blob)) > 512 * 1024
    assert not equality._same_transcript('u', blob, bytes(blob))  # pyright: ignore[reportPrivateUsage]


def test_a_small_transcript_refused_for_its_shape_still_writes():
    """Main writes when its inline decode refuses a transcript for its shape (a 257-character anchor); only a refusal
    for size takes the streamed comparison."""
    blob = zlib.compress(json.dumps([{'id': 'x' * 257, 'text': 'hello', 'start': 0.0, 'end': 1.0}]).encode())
    assert not equality._same_transcript('u', blob, bytes(blob))  # pyright: ignore[reportPrivateUsage]
