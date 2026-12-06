"""SCA-3508 site census: every batch privacy check is attributed to its site without extra reads."""

import json
from datetime import datetime, timezone

import pytest

from database import batch_pipeline_privacy as privacy, privacy_check_metrics as metrics
from database.batch_privacy_attempt import batch_privacy_attempt
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreDocument

UID = 'census-owner'
SITE = 'utils.sync.census_probe:probe'


def _db(*, deleted=False):
    rows = {
        ('users', UID): {'data_protection_level': 'standard'},
        ('batch_pipeline_privacy', privacy.privacy_owner_key(UID)): {
            'memo_token': 'a' * 32,
            'memo_schema': 1,
            'generation': 0,
        },
        ('users', UID, 'conversations', 'c'): {
            'record_lane_owner': 'batch_live_v1',
            'private_cloud_sync_enabled': True,
        },
    }
    if deleted:
        rows[('users', UID, 'deleted_conversations', 'c')] = {'deleted_at': 1}
    return StrictFirestore(rows)


def _checks(kind, txn='true', site=SITE):
    return metrics.CHECK_CENSUS.labels(site, kind, txn)._value.get()


def _walks(site=SITE):
    for metric in metrics.FULL_WALK_DOCS.collect():
        for sample in metric.samples:
            if sample.name == 'bpp_full_walk_docs_count' and sample.labels == {'site': site}:
                return sample.value
    return 0.0


def _walk_sum(site=SITE):
    for metric in metrics.FULL_WALK_DOCS.collect():
        for sample in metric.samples:
            if sample.name == 'bpp_full_walk_docs_sum' and sample.labels == {'site': site}:
                return sample.value
    return 0.0


def _run_from_site(source, **names):
    """Run ``source`` from a frame whose module and function look like a production check site."""
    namespace = {'__name__': 'utils.sync.census_probe', 'privacy': privacy, **names}
    exec(compile(f'def probe():\n    return {source}\n', 'census_probe.py', 'exec'), namespace)
    return namespace['probe']()


READS = []


@pytest.fixture(autouse=True)
def _levers(monkeypatch):
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', json.dumps({'bpp_generation_memo': 100, 'bpp_owner_memo': 0}))
    original = StrictFirestoreDocument.get
    READS.clear()

    def get(ref, **kwargs):
        READS.append(ref.path)
        result = original(ref, **kwargs)
        result.update_time = datetime(2026, 12, 3, tzinfo=timezone.utc) if result.exists else None
        return result

    monkeypatch.setattr(StrictFirestoreDocument, 'get', get)


def test_full_walk_is_counted_once_with_its_non_token_reads():
    db = _db()
    before_checks, before_walks, before_docs = _checks('full_walk'), _walks(), _walk_sum()
    before_reads = metrics.FULL_WALK_READS.labels(SITE)._value.get()
    reads_before = len(READS)
    assert (
        _run_from_site(
            'privacy.assert_batch_write_allowed(db, db.transaction(), UID, conversation_ids=["c"])', db=db, UID=UID
        )
        == 0
    )
    assert _checks('full_walk') == before_checks + 1
    assert _walks() == before_walks + 1
    # account_deletions + users + deleted_conversations + conversations; the token is not a walk document.
    assert _walk_sum() - before_docs == 4
    assert metrics.FULL_WALK_READS.labels(SITE)._value.get() - before_reads == 4
    assert len(READS) - reads_before == 5  # the census itself reads nothing


def test_attempt_memo_hit_is_token_only():
    db = _db()
    with batch_privacy_attempt():
        _run_from_site(
            'privacy.assert_batch_write_allowed(db, db.transaction(), UID, conversation_ids=["c"])', db=db, UID=UID
        )
        before = _checks('token_only')
        _run_from_site(
            'privacy.assert_batch_write_allowed(db, db.transaction(), UID, conversation_ids=["c"])', db=db, UID=UID
        )
    assert _checks('token_only') == before + 1


def test_refusal_is_a_walk_and_nontransactional_is_labelled():
    db = _db(deleted=True)
    before = _checks('full_walk', txn='false')
    with pytest.raises(privacy.BatchPrivacyBlocked):
        _run_from_site('privacy.assert_batch_write_allowed(db, None, UID, conversation_ids=["c"])', db=db, UID=UID)
    assert _checks('full_walk', txn='false') == before + 1


def test_unreadable_authority_is_unavailable(monkeypatch):
    db = _db()

    def boom(*_args, **_kwargs):
        raise RuntimeError('synthetic outage')

    monkeypatch.setattr(metrics, 'read_snapshot', boom)
    before = _checks('unavailable')
    with pytest.raises(RuntimeError):
        _run_from_site(
            'privacy.assert_batch_write_allowed(db, db.transaction(), UID, conversation_ids=["c"])', db=db, UID=UID
        )
    assert _checks('unavailable') == before + 1


def test_site_cap_bounds_label_cardinality(monkeypatch):
    monkeypatch.setattr(metrics, '_CENSUS_SITES', set())
    monkeypatch.setattr(metrics, '_CENSUS_SITE_CAP', 1)
    db = _db()
    _run_from_site(
        'privacy.assert_batch_write_allowed(db, db.transaction(), UID, conversation_ids=["c"])', db=db, UID=UID
    )
    before = _checks('full_walk', site='other')
    privacy.assert_batch_write_allowed(db, db.transaction(), UID, conversation_ids=['c'])
    assert _checks('full_walk', site='other') == before + 1


def test_census_failure_never_changes_the_decision(monkeypatch):
    monkeypatch.setattr(metrics.CHECK_CENSUS, 'labels', lambda *a: (_ for _ in ()).throw(RuntimeError('boom')))
    monkeypatch.setattr(metrics.FULL_WALK_DOCS, 'labels', lambda *a: (_ for _ in ()).throw(RuntimeError('boom')))
    db = _db()
    assert privacy.assert_batch_write_allowed(db, db.transaction(), UID, conversation_ids=['c']) == 0
    with pytest.raises(privacy.BatchPrivacyBlocked):
        privacy.assert_batch_write_allowed(_db(deleted=True), None, UID, conversation_ids=['c'])


def test_batch_worker_exports_the_census_counters():
    """Worker job children export only allowlisted counters; the worker is the largest check origin."""
    from utils.sync.worker_privacy_metrics import COUNTERS

    assert {'bpp_check', 'bpp_full_walk_reads'} <= COUNTERS


def test_token_only_follow_up_check_is_counted_without_changing_call_totals(monkeypatch):
    """Panel F3: the census marks the projection follow-up check; privacy_check_calls_total keeps its meaning."""
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', json.dumps({'bpp_generation_memo': 100, 'bpp_owner_memo': 0}))
    monkeypatch.setattr(privacy, 'ttl_disabled', lambda: False)
    db = _db()
    calls = metrics.CALLS.labels('batch', 'live')._value.get()
    before = _checks('token_only', txn='false')
    _run_from_site('privacy.matches_live_privacy_version(db, UID, 0, ("x",))', db=db, UID=UID)
    assert _checks('token_only', txn='false') == before + 1
    assert metrics.CALLS.labels('batch', 'live')._value.get() == calls


@pytest.mark.parametrize(
    'config',
    [
        'cloud_run_gmp_sidecar.yaml',
        'cloud_run_gmp_sync.yaml',
        'cloud_run_gmp_backend_sync.yaml',
        'cloud_run_gmp_projection_pump.yaml',
    ],
)
def test_cloud_run_scrapes_keep_the_census(config):
    """Panel F1/F2: every Cloud Run GMP keep rule that keeps privacy metrics keeps the census too."""
    import re
    from pathlib import Path

    text = (Path(__file__).resolve().parents[2] / 'deploy' / config).read_text()
    (line,) = [line for line in text.splitlines() if 'privacy_ttl_cache_disabled' in line]
    pattern = line.split('regex:', 1)[1].strip().strip("'")
    for name in (
        'bpp_check_total',
        'bpp_full_walk_reads_total',
        'bpp_full_walk_docs_bucket',
        'bpp_full_walk_docs_count',
        'bpp_full_walk_docs_sum',
    ):
        assert re.fullmatch(pattern, name), (config, name)
