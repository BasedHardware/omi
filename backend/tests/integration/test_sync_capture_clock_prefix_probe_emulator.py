"""SCA-6365: the capture-clock prefix probe against a real Firestore emulator.

``retained_offsets`` is a non-transactional, strongly consistent read. The
probe adds one keys range query in front of the unchanged BatchGet. These
tests prove the document-ID bounds the SDK actually sends, that a committed
anchor is still found, what a creation racing an empty probe does, that a
malformed anchor still raises, that the kill switch restores the old path,
and that the billed-read probe attributes the probe query to the same caller.
"""

from __future__ import annotations

import json
import os
import uuid
from urllib.parse import urlsplit

import pytest
from google.api_core.exceptions import InvalidArgument
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter
from google.cloud.firestore_v1.query import Query

from database import sync_capture_clock as anchors
from testing.firestore_read_budget import delta_reads, snapshot_reads

pytestmark = pytest.mark.integration

CALLER = 'database.sync_capture_clock:retained_offsets'
SCOPES = [uuid.UUID(int=i).hex * 2 for i in range(1, 6)]  # 64-hex, like the sha256 scopes in production


@pytest.fixture
def client(monkeypatch):
    host = os.getenv('FIRESTORE_EMULATOR_HOST', '')
    if not host:
        pytest.skip('requires a dedicated loopback Firestore emulator')
    assert urlsplit(f'http://{host}').hostname in {'127.0.0.1', 'localhost', '::1'}
    db = firestore.Client(project=f'demo-capture-clock-{uuid.uuid4().hex[:8]}', credentials=AnonymousCredentials())
    monkeypatch.setattr(anchors, 'get_firestore_client', lambda: db)
    monkeypatch.delenv(anchors.PREFIX_PROBE_KILL_SWITCH_ENV, raising=False)
    return db


def _owner(db):
    uid = f'synthetic-capture-clock-{uuid.uuid4().hex}'
    return uid, db.collection('users').document(uid).collection('sync_assignment')


def _reads(before) -> dict[str, float]:
    kinds: dict[str, float] = {}
    for labels, value in delta_reads(before).by_caller.items():
        parsed = json.loads(labels)
        if parsed.get('caller') == CALLER:
            kinds[parsed['kind']] = kinds.get(parsed['kind'], 0) + value
    return kinds


def _both_paths(monkeypatch, uid, scopes):
    """Return ``(probe result, probe reads, BatchGet-only result, BatchGet-only reads)``."""
    monkeypatch.setenv(anchors.PREFIX_PROBE_KILL_SWITCH_ENV, 'true')
    before = snapshot_reads()
    probed = anchors.retained_offsets(uid, scopes)
    probed_reads = _reads(before)
    monkeypatch.setenv(anchors.PREFIX_PROBE_KILL_SWITCH_ENV, 'false')
    before = snapshot_reads()
    legacy = anchors.retained_offsets(uid, scopes)
    legacy_reads = _reads(before)
    monkeypatch.delenv(anchors.PREFIX_PROBE_KILL_SWITCH_ENV)
    return probed, probed_reads, legacy, legacy_reads


def test_sdk_document_id_bounds_must_be_references_and_select_only_the_anchor_prefix(client):
    _, collection = _owner(client)
    inside = [f'capture-clock-{SCOPES[0]}', f'capture-clock-{SCOPES[1]}']
    # Neighbours on both sides of the range, the bounds themselves, and the
    # other sync_assignment ids (day index, ``recent``) that share the collection.
    outside = ['capture-clock', 'capture-clocj-z', 'capture-clock.', 'capture-clockz', 'recent', '2026-11-02']
    for name in inside + outside:
        collection.document(name).set({'synthetic': True})

    bare = collection.where(filter=FieldFilter('__name__', '>=', 'capture-clock-')).where(
        filter=FieldFilter('__name__', '<', 'capture-clock.')
    )
    with pytest.raises(InvalidArgument, match='must be a Key'):
        list(bare.stream())

    lower, upper = collection.document(anchors.ANCHOR_PREFIX), collection.document('capture-clock.')
    ranged = collection.where(filter=FieldFilter('__name__', '>=', lower)).where(
        filter=FieldFilter('__name__', '<', upper)
    )
    assert sorted(doc.id for doc in ranged.stream()) == sorted(inside)
    request = ranged.limit(1)._to_protobuf()
    sent = [f.field_filter.value.reference_value for f in request.where.composite_filter.filters]
    assert sent == [lower._document_path, upper._document_path]


def test_owner_without_anchors_costs_one_query_read_and_matches_the_batchget(client, monkeypatch):
    uid, collection = _owner(client)
    collection.document('recent').set({'synthetic': True})  # non-anchor sync_assignment rows stay outside the range
    probed, probed_reads, legacy, legacy_reads = _both_paths(monkeypatch, uid, SCOPES)
    assert probed == legacy == {}
    assert probed_reads == {'query': 1}
    assert legacy_reads == {'not_found': len(SCOPES)}


def test_anchor_committed_before_the_read_is_found(client, monkeypatch):
    uid, _ = _owner(client)
    # The real transactional writer, committed before the reader starts.
    offset = anchors.frozen_offset(uid, SCOPES[0], 2_000.0, 1_000.0, raw_start=1_500.0, lower_bound=0.0)
    probed, probed_reads, legacy, legacy_reads = _both_paths(monkeypatch, uid, SCOPES)
    assert probed == legacy == {SCOPES[0]: offset}
    # Positive path: the probe's one document plus the unchanged BatchGet.
    assert probed_reads == {'query': 1, 'lookup': 1, 'not_found': len(SCOPES) - 1}
    assert legacy_reads == {'lookup': 1, 'not_found': len(SCOPES) - 1}


def test_anchor_for_another_scope_takes_the_batchget_and_returns_only_requested_scopes(client, monkeypatch):
    uid, _ = _owner(client)
    anchors.frozen_offset(uid, SCOPES[4], 2_000.0, 1_000.0, raw_start=1_500.0, lower_bound=0.0)
    probed, probed_reads, legacy, legacy_reads = _both_paths(monkeypatch, uid, SCOPES[:2])
    assert probed == legacy == {}
    assert probed_reads == {'query': 1, 'not_found': 2}
    assert legacy_reads == {'not_found': 2}


@pytest.mark.parametrize('row', [{'version': 2, 'offset': 1.0}, {'version': 1, 'offset': 'x'}, {'version': 1}])
def test_malformed_anchor_still_raises_on_both_paths(client, monkeypatch, row):
    uid, collection = _owner(client)
    collection.document(f'capture-clock-{SCOPES[0]}').set(row)
    monkeypatch.setenv(anchors.PREFIX_PROBE_KILL_SWITCH_ENV, 'true')
    with pytest.raises(ValueError, match='invalid retained capture-clock anchor'):
        anchors.retained_offsets(uid, SCOPES)
    monkeypatch.setenv(anchors.PREFIX_PROBE_KILL_SWITCH_ENV, 'false')
    with pytest.raises(ValueError, match='invalid retained capture-clock anchor'):
        anchors.retained_offsets(uid, SCOPES)


def test_anchor_created_just_after_an_empty_probe(client, monkeypatch):
    """The race the probe could add, if any, and why it is the race main already has.

    The anchor commits after the probe has read and before ``retained_offsets``
    returns. The call answers ``{}``: the same answer main's BatchGet gives when
    it reads at that instant. ``retained_offsets`` is not the authority for the
    offset. ``frozen_offset`` re-reads the anchor inside its own transaction,
    so the later writer adopts the committed offset instead of minting a second
    one, and the next retained read finds it.
    """
    uid, collection = _owner(client)
    original_get = Query.get
    committed = {}

    def probe_then_commit(self, *args, **kwargs):
        result = original_get(self, *args, **kwargs)
        if not committed:
            assert result == []
            committed['offset'] = anchors.frozen_offset(
                uid, SCOPES[0], 2_000.0, 1_000.0, raw_start=1_500.0, lower_bound=0.0
            )
            # Main's BatchGet would see the anchor only if it read after this commit.
            assert collection.document(f'capture-clock-{SCOPES[0]}').get().exists
        return result

    monkeypatch.setenv(anchors.PREFIX_PROBE_KILL_SWITCH_ENV, 'true')
    monkeypatch.setattr(Query, 'get', probe_then_commit)
    assert anchors.retained_offsets(uid, SCOPES) == {}
    monkeypatch.setattr(Query, 'get', original_get)

    # A competing writer with a different clock adopts the committed anchor.
    adopted = anchors.frozen_offset(uid, SCOPES[0], 9_000.0, 1_000.0, raw_start=8_500.0, lower_bound=0.0)
    assert adopted == committed['offset'] == 1_000.0
    assert anchors.retained_offsets(uid, SCOPES) == {SCOPES[0]: committed['offset']}


def test_probe_errors_propagate_instead_of_reading_as_empty(client, monkeypatch):
    uid, _ = _owner(client)

    def unavailable(self, *args, **kwargs):
        raise InvalidArgument('synthetic probe failure')

    monkeypatch.setenv(anchors.PREFIX_PROBE_KILL_SWITCH_ENV, 'true')
    monkeypatch.setattr(Query, 'get', unavailable)
    with pytest.raises(InvalidArgument):
        anchors.retained_offsets(uid, SCOPES)
