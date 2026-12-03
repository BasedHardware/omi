"""SCA-3508 (c'): the shared owner privacy certificate (BPP_CERT_MODE off|shadow|on).

Covers the earlier design review (SCA-3508 01a238b2) points 1-4 and the
00:49Z change requests that are code: one Redis-error behaviour (walk live),
no mint or reuse with a missing, malformed, frozen or unreadable epoch,
attempt-local acceptance with the commit budget, and pre-call rechecks.
"""

from datetime import datetime, timedelta, timezone
import inspect
import json

import fakeredis
from google.api_core import exceptions as google_errors
import pytest

from database import batch_pipeline_privacy as privacy
from database import batch_privacy_cert as cert
from database import batch_privacy_owner_cache as storage
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreDocument

UID = 'cert-test-owner'
OWNER = privacy.privacy_owner_key(UID)
TOKEN = ('batch_pipeline_privacy', OWNER)
USER = ('users', UID)
SOURCE = ('users', UID, 'conversations', 'source')
OTHER = ('users', UID, 'conversations', 'other')
TOMBSTONE = ('users', UID, 'deleted_conversations', 'source')
EPOCH = (cert.EPOCH_COLLECTION, cert.EPOCH_DOCUMENT)
T0 = datetime(2026, 12, 3, 1, 0, tzinfo=timezone.utc)


class World:
    def __init__(self, monkeypatch):
        self.db = StrictFirestore(
            {
                USER: {'data_protection_level': 'standard'},
                SOURCE: {'record_lane_owner': 'batch_live_v1', 'private_cloud_sync_enabled': True},
                OTHER: {'record_lane_owner': 'batch_live_v1', 'private_cloud_sync_enabled': True},
                TOKEN: {'memo_token': 'a' * 32, 'memo_schema': 1, 'generation': 7},
                EPOCH: {'value': 'e' * 32, 'frozen': False},
            }
        )
        self.db._database_string = 'projects/synthetic/databases/(default)'
        self.reads: list[tuple] = []
        self.now = [T0]  # server clock: every snapshot's read_time
        self.revision = [T0 - timedelta(days=1)]  # token update_time
        self.redis = fakeredis.FakeRedis()
        self.next_id = 0
        world = self
        original = StrictFirestoreDocument.get

        def get(ref, **kwargs):
            if ref.path == EPOCH and world.epoch_error:
                raise google_errors.ServiceUnavailable('synthetic epoch outage')
            world.reads.append(ref.path)
            result = original(ref, **kwargs)
            result.update_time = world.revision[0] if result.exists else None
            result.read_time = world.now[0]
            return result

        self.epoch_error = False
        monkeypatch.setattr(StrictFirestoreDocument, 'get', get)
        monkeypatch.setattr(storage, '_redis', lambda: self.redis)
        monkeypatch.setattr(storage, '_redis_retry_at', 0.0)
        monkeypatch.setattr(privacy, 'ttl_disabled', lambda: False)
        monkeypatch.setattr(cert, '_epochs', {})
        monkeypatch.setattr(cert, '_accepted', {})
        # Serving-path tests pin the owner outside the 1 % parallel-walk sample.
        monkeypatch.setattr(cert, 'parallel_sample', lambda _uid: False)
        monkeypatch.setenv('REDIS_DB_HOST', 'synthetic')
        monkeypatch.setenv('FIRESTORE_READ_LEVERS', json.dumps({'bpp_shared_owner_cache': 100}))
        monkeypatch.setenv('BPP_CERT_MODE', 'on')

    def transaction(self):
        tx = self.db.transaction()
        self.next_id += 1
        tx._id = b'tx-%d' % self.next_id
        return tx

    def check(self, ids=('source',), site='store_post_intake', tx=None, **kwargs):
        tx = tx or self.transaction()
        return privacy.assert_batch_write_allowed(
            self.db, tx, UID, conversation_ids=list(ids), cert_site=site, **kwargs
        )

    def walked(self):
        return SOURCE in self.reads or OTHER in self.reads

    def certificate(self):
        return storage.read_certificate(self.db, OWNER)


@pytest.fixture
def w(monkeypatch):
    world = World(monkeypatch)
    yield world
    world.redis.close()


def count(counter, *labels):
    return counter.labels(*labels)._value.get()


# --- mode parsing and rollout cohort ----------------------------------------------------------
@pytest.mark.parametrize(
    'raw, expected',
    [('', 'off'), ('off', 'off'), ('shadow', 'shadow'), ('ON', 'on'), ('serve', 'off'), ('true', 'off'), ('1', 'off')],
)
def test_unknown_values_are_off(raw, expected):
    assert cert.mode({'BPP_CERT_MODE': raw}) == expected


def test_expired_shadow_is_off(monkeypatch):
    from config import refactor_modes

    monkeypatch.setattr(refactor_modes, 'SHADOW_EXPIRES', {'BPP_CERT_MODE': '2026-01-01'})
    assert cert.mode({'BPP_CERT_MODE': 'shadow'}) == 'off'
    assert cert.mode({'BPP_CERT_MODE': 'on'}) == 'on'


def test_on_serves_only_the_lever_cohort(w, monkeypatch):
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', json.dumps({'bpp_shared_owner_cache': 0}))
    assert cert.owner_mode(UID) == 'shadow'
    assert w.check() == 7 and w.certificate() is not None
    w.reads.clear()
    assert w.check() == 7
    assert w.walked(), 'outside the cohort the live walk still decides'


_REAL_PARALLEL_SAMPLE = cert.parallel_sample


def _sampled_uid(want: bool) -> str:
    return next(f'uid-{n}' for n in range(100_000) if _REAL_PARALLEL_SAMPLE(f'uid-{n}') is want)


def test_parallel_sample_is_one_percent_of_the_serving_cohort():
    sampled = sum(_REAL_PARALLEL_SAMPLE(f'uid-{n}') for n in range(20_000))
    assert 140 <= sampled <= 260


def test_on_keeps_a_one_percent_live_sample_comparing_by_cohort(w, monkeypatch):
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', json.dumps({'bpp_shared_owner_cache': 100}))
    monkeypatch.setattr(cert, 'parallel_sample', _REAL_PARALLEL_SAMPLE)
    assert cert.owner_mode(_sampled_uid(False)) == 'on'
    assert cert.owner_mode(_sampled_uid(True)) == 'sample'
    monkeypatch.setattr(cert, 'parallel_sample', lambda _uid: True)
    assert cert.owner_mode(UID) == 'sample'
    agree = count(cert.DECISIONS, 'store_post_intake', 'sample', 'agree')
    hits = count(cert.HITS, 'store_post_intake', 'sample')
    assert w.check() == 7 and w.certificate() is not None
    w.reads.clear()
    assert w.check() == 7
    assert w.walked(), 'the sampled owner still walks live while on'
    assert count(cert.HITS, 'store_post_intake', 'sample') == hits + 1
    assert count(cert.DECISIONS, 'store_post_intake', 'sample', 'agree') == agree + 2


def test_serving_fallbacks_are_not_counted_as_comparisons(w, monkeypatch):
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', json.dumps({'bpp_shared_owner_cache': 100}))
    monkeypatch.setattr(cert, 'parallel_sample', lambda _uid: False)
    before = sum(count(cert.DECISIONS, 'store_post_intake', c, o) for c in cert.COHORTS for o in cert.OUTCOMES)
    assert w.check() == 7
    after = sum(count(cert.DECISIONS, 'store_post_intake', c, o) for c in cert.COHORTS for o in cert.OUTCOMES)
    assert after == before


def test_off_never_touches_redis_or_the_epoch(w, monkeypatch):
    monkeypatch.setenv('BPP_CERT_MODE', 'off')
    assert w.check() == 7
    assert EPOCH not in w.reads and w.redis.keys() == []


# --- minting and serving ----------------------------------------------------------------------
def test_live_walk_mints_and_the_next_check_reads_only_the_token(w):
    assert w.check() == 7
    entry = w.certificate()
    assert entry.issued_at == T0.timestamp() and entry.generation == 7 and entry.epoch == 'e' * 32
    assert UID.encode() not in w.redis.keys()[0] and b'source' not in w.redis.get(w.redis.keys()[0])
    w.reads.clear()
    hits = count(cert.HITS, 'store_post_intake', 'on')
    assert w.check() == 7
    assert w.reads == [TOKEN]
    assert count(cert.HITS, 'store_post_intake', 'on') == hits + 1


def test_a_hit_never_extends_issued_at(w):
    w.check()
    w.now[0] = T0 + timedelta(seconds=100)
    w.check()
    assert w.certificate().issued_at == T0.timestamp()


def test_redirect_hops_are_covered(w):
    w.db.rows[SOURCE] = {'deleted': True, 'sync_merged_into': 'other'}
    assert w.check() == 7
    w.reads.clear()
    assert w.check(ids=('other',)) == 7
    assert w.reads == [TOKEN]


def test_shadow_never_serves_and_counts_agreement(w, monkeypatch):
    monkeypatch.setenv('BPP_CERT_MODE', 'shadow')
    w.check()
    agree = count(cert.DECISIONS, 'store_post_intake', 'shadow', 'agree')
    shadow_hits = count(cert.HITS, 'store_post_intake', 'shadow')
    w.reads.clear()
    assert w.check() == 7
    assert w.walked()
    assert count(cert.DECISIONS, 'store_post_intake', 'shadow', 'agree') == agree + 1
    assert count(cert.HITS, 'store_post_intake', 'shadow') == shadow_hits + 1


def test_shadow_counts_an_unfenced_change_as_cert_allow_full_deny(w, monkeypatch):
    """An unfenced writer (Go before SCA-6041, console) tombstones without rotating the token."""
    w.check()
    w.db.rows[TOMBSTONE] = {}
    monkeypatch.setenv('BPP_CERT_MODE', 'shadow')
    unsafe = count(cert.DECISIONS, 'store_post_intake', 'shadow', 'cert_allow_full_deny')
    with pytest.raises(privacy.BatchPrivacyBlocked, match='conversation_deleted'):
        w.check()
    assert count(cert.DECISIONS, 'store_post_intake', 'shadow', 'cert_allow_full_deny') == unsafe + 1
    # This is exactly the exposure the 1 h shadow gate and SCA-6041 exist for:
    # in on mode the certificate would still allow within its lifetime.
    monkeypatch.setenv('BPP_CERT_MODE', 'on')
    assert w.check() == 7


# --- invalidation -----------------------------------------------------------------------------
def test_token_rotation_invalidates(w):
    w.check()
    w.db.rows[TOKEN] = {**w.db.rows[TOKEN], 'memo_token': 'b' * 32}
    w.db.rows[TOMBSTONE] = {}
    mismatches = count(cert.FALLBACKS, 'store_post_intake', 'mismatch')
    with pytest.raises(privacy.BatchPrivacyBlocked, match='conversation_deleted'):
        w.check()
    assert count(cert.FALLBACKS, 'store_post_intake', 'mismatch') == mismatches + 1


def test_server_revision_alone_invalidates(w):
    w.check()
    w.revision[0] += timedelta(seconds=1)  # the same opaque token replayed by another writer
    w.reads.clear()
    w.check()
    assert w.walked()


@pytest.mark.parametrize('field', ['blocked', 'purging', 'memo_blocked'])
def test_blocked_purging_or_memo_blocked_owner_never_accepts(w, field):
    w.check()
    w.db.rows[TOKEN] = {**w.db.rows[TOKEN], field: True}
    w.reads.clear()
    try:
        w.check()
    except privacy.BatchPrivacyBlocked:
        pass
    assert w.walked() or USER in w.reads


def test_generation_and_expected_generation_mismatch_walk(w):
    w.check()
    w.reads.clear()
    with pytest.raises(privacy.BatchPrivacyBlocked, match='privacy_generation_changed'):
        w.check(expected_generation=8)
    assert USER in w.reads


def test_scope_widening_walks_and_mints_the_union(w):
    w.check(ids=('source',))
    scopes = count(cert.FALLBACKS, 'store_post_intake', 'scope')
    w.reads.clear()
    assert w.check(ids=('source', 'other')) == 7
    assert OTHER in w.reads
    assert count(cert.FALLBACKS, 'store_post_intake', 'scope') == scopes + 1
    w.reads.clear()
    assert w.check(ids=('other',)) == 7
    assert w.reads == [TOKEN]


# --- server-time expiry -----------------------------------------------------------------------
@pytest.mark.parametrize(
    'site, age, hit',
    [
        ('store_intake', 300 - 270, True),
        ('store_intake', 300 - 269, False),
        ('store_post_intake', 300 - 269, True),
        ('store_post_intake', 900 - 270, True),
        ('store_post_intake', 900 - 269, False),
        ('projection_session', 900 - 270, True),
        ('projection_session', 900 - 269, False),
    ],
)
def test_expiry_is_static_per_site_and_uses_server_time(w, site, age, hit):
    """No token rotation: only server time moves. The 270 s Firestore transaction
    lifetime is reserved inside L, so an accepted commit lands by issued_at + L."""
    w.check()
    w.now[0] = T0 + timedelta(seconds=age)
    w.reads.clear()
    w.check(site=site)
    assert (w.reads == [TOKEN]) is hit


def test_intake_never_accepts_an_entry_older_than_300s_even_one_minted_later(w):
    w.now[0] = T0
    w.check(site='projection_session')  # minted after intake, post-intake site
    w.now[0] = T0 + timedelta(seconds=290)
    w.reads.clear()
    w.check(site='store_intake')
    assert w.walked()


def test_store_site_defaults_to_intake_and_admission_wins_over_post_intake():
    assert cert.store_site() == 'store_intake'
    with cert.post_intake_scope():
        assert cert.store_site() == 'store_post_intake'
        with cert.intake_scope():
            assert cert.store_site() == 'store_intake'


def test_listed_post_intake_origins_only(monkeypatch):
    from database import firestore_read_origin

    monkeypatch.setattr(firestore_read_origin, 'current_read_origin', lambda: 'http:/v2/sync-local-files')
    assert cert.store_site() == 'store_intake'
    monkeypatch.setattr(firestore_read_origin, 'current_read_origin', lambda: 'http:/v2/enrichment/run')
    assert cert.store_site() == 'store_post_intake'
    with cert.intake_scope():
        assert cert.store_site() == 'store_intake'


def test_unlisted_site_never_uses_a_certificate(w):
    w.check()
    w.reads.clear()
    w.check(site='some_new_site')
    assert w.walked()


# --- attempt-local acceptance and the commit budget -------------------------------------------
def test_retry_that_crosses_expiry_walks_in_that_attempt(w):
    """No token rotation: the retry's own token read is past issued_at + L - 270 s."""
    w.check()
    first = w.transaction()
    w.now[0] = T0 + timedelta(seconds=620)
    w.reads.clear()
    w.check(tx=first)
    assert w.reads == [TOKEN] and cert.transaction_id(first) in cert._accepted
    retry = w.transaction()  # a retry is a new transaction id and a new token read
    w.now[0] = T0 + timedelta(seconds=640)
    w.reads.clear()
    w.check(tx=retry)
    assert w.walked() and cert.transaction_id(retry) not in cert._accepted


def test_commit_budget_aborts_a_slow_attempt(w, monkeypatch):
    tx = w.transaction()
    assert cert.register_acceptance(tx, 100.0, 'store_post_intake')
    monkeypatch.setattr(cert.time, 'monotonic', lambda: 100.0 + cert.COMMIT_BUDGET_SECONDS + 0.001)
    budget = count(cert.FALLBACKS, 'store_post_intake', 'commit_budget')
    with pytest.raises(google_errors.Aborted):
        cert.enforce_commit({'transaction': tx._id, 'writes': []}, {})
    assert count(cert.FALLBACKS, 'store_post_intake', 'commit_budget') == budget + 1
    assert tx._id not in cert._accepted  # never carried to the retry


def test_commit_inside_budget_gets_the_deadline_and_no_resend(w, monkeypatch):
    tx = w.transaction()
    assert cert.register_acceptance(tx, 100.0, 'store_post_intake')
    assert cert.register_acceptance(tx, 105.0, 'store_post_intake')  # earliest send wins
    monkeypatch.setattr(cert.time, 'monotonic', lambda: 100.0 + cert.COMMIT_BUDGET_SECONDS - 0.5)
    kwargs = {'timeout': 60.0, 'retry': object()}
    cert.enforce_commit({'transaction': tx._id}, kwargs)
    assert kwargs == {'timeout': cert.COMMIT_DEADLINE_SECONDS, 'retry': None}
    untouched = {'timeout': 60.0}
    cert.enforce_commit({'transaction': b'other-attempt'}, untouched)
    assert untouched == {'timeout': 60.0}


def test_commit_budget_is_wired_into_the_installed_commit_fence():
    from database import batch_privacy_write_fence as fence

    assert 'enforce_certificate_commit(source, kwargs)' in inspect.getsource(fence._wrap_commit)


def test_unbegun_or_read_only_transaction_never_accepts(w):
    w.check()
    for tx in (w.db.transaction(), w.transaction()):
        if tx._id is not None:
            tx._read_only = True
        w.reads.clear()
        privacy.assert_batch_write_allowed(w.db, tx, UID, conversation_ids=['source'], cert_site='store_post_intake')
        assert w.walked()


def test_registry_full_fails_closed(w, monkeypatch):
    w.check()
    monkeypatch.setattr(cert, '_ACCEPTED_MAX', 0)
    w.reads.clear()
    assert w.check() == 7
    assert w.walked()


# --- global epoch -----------------------------------------------------------------------------
@pytest.mark.parametrize(
    'row', [None, {'value': 'e' * 32, 'frozen': True}, {'value': 7, 'frozen': False}, {'value': 'e' * 32}]
)
def test_missing_frozen_or_malformed_epoch_never_mints_or_accepts(w, row):
    w.check()  # a certificate under the good epoch
    cert._epochs.clear()
    if row is None:
        del w.db.rows[EPOCH]
    else:
        w.db.rows[EPOCH] = row
    w.redis.flushall()
    w.reads.clear()
    assert w.check() == 7
    assert w.walked() and w.certificate() is None, 'no mint'
    # and an entry minted before the freeze is not accepted either
    w.db.rows[EPOCH] = {'value': 'e' * 32, 'frozen': False}
    cert._epochs.clear()
    w.check()
    cert._epochs.clear()
    if row is None:
        del w.db.rows[EPOCH]
    else:
        w.db.rows[EPOCH] = row
    w.reads.clear()
    w.check()
    assert w.walked()


def test_unreadable_epoch_is_frozen_for_5s_then_read_again(w, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(cert.time, 'monotonic', lambda: clock[0])
    w.epoch_error = True
    epochs = count(cert.EPOCH_FETCHES, 'unreadable')
    assert w.check() == 7 and w.certificate() is None
    w.check()
    assert count(cert.EPOCH_FETCHES, 'unreadable') == epochs + 1  # cached as frozen
    w.epoch_error = False
    clock[0] += cert.EPOCH_UNREADABLE_SECONDS
    w.check()
    assert w.certificate() is not None


def test_epoch_is_cached_60s_and_a_new_value_invalidates(w, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(cert.time, 'monotonic', lambda: clock[0])
    w.check()
    w.db.rows[EPOCH] = {'value': 'f' * 32, 'frozen': False}
    w.reads.clear()
    w.check()
    assert w.reads == [TOKEN], 'served within the 60 s convergence window'
    clock[0] += cert.EPOCH_CACHE_SECONDS
    w.reads.clear()
    w.check()
    assert w.walked(), 'a new epoch value kills every earlier certificate'


# --- one Redis behaviour: walk live, never raise ----------------------------------------------
def test_redis_errors_walk_live(w, monkeypatch):
    from redis.exceptions import ConnectionError

    w.check()

    def broken(*args, **kwargs):
        raise ConnectionError('synthetic outage')

    monkeypatch.setattr(w.redis, 'get', broken)
    monkeypatch.setattr(w.redis, 'set', broken)
    w.reads.clear()
    assert w.check() == 7
    assert w.walked()
    # During the cooldown the check is not even attempted.
    w.reads.clear()
    down = count(cert.FALLBACKS, 'store_post_intake', 'redis_down')
    assert w.check() == 7
    assert w.walked() and count(cert.FALLBACKS, 'store_post_intake', 'redis_down') == down + 1


def test_malformed_entry_walks_live(w):
    w.check()
    (key,) = w.redis.keys()
    w.redis.set(key, b'[1, 2]')
    w.reads.clear()
    assert w.check() == 7
    assert w.walked()


def test_unreadable_token_keeps_raising_and_never_mints(w, monkeypatch):
    from database import privacy_check_metrics as metrics

    def broken(*args, **kwargs):
        raise google_errors.ServiceUnavailable('synthetic outage')

    monkeypatch.setattr(metrics, 'read_snapshot', broken)
    with pytest.raises(google_errors.ServiceUnavailable):
        w.check()
    assert w.redis.keys() == []


def test_negative_cache_walk_never_mints(w, monkeypatch):
    monkeypatch.setenv(
        'FIRESTORE_READ_LEVERS', json.dumps({'bpp_shared_owner_cache': 100, 'privacy_negative_lookup_cache': 100})
    )
    w.check()
    assert w.certificate() is None


def test_old_v1_entries_are_never_read(w):
    w.redis.set(f'batch-privacy-owner:v1:x:{OWNER}', b'anything')
    w.reads.clear()
    w.check()
    assert w.walked()


# --- Postgres store exclusion -----------------------------------------------------------------
def test_postgres_store_never_uses_a_certificate():
    from database.jobstore import postgres_store

    source = inspect.getsource(postgres_store.PostgresStore.check_privacy_for)
    assert 'cert_site' not in source


def test_check_without_a_site_never_touches_redis(w):
    privacy.assert_batch_write_allowed(w.db, w.transaction(), UID, conversation_ids=['source'])
    assert w.redis.keys() == []


# --- nontransactional pre-call checks ---------------------------------------------------------
def test_precall_off_reads_nothing(w, monkeypatch):
    monkeypatch.setenv('BPP_CERT_MODE', 'off')
    permit = cert.authorize_precall(w.db, UID, ('source',), 'stt_precall')
    assert permit.source == 'off' and w.reads == []


def test_precall_hit_reads_one_token_and_miss_walks_without_minting(w):
    permit = cert.authorize_precall(w.db, UID, ('source',), 'stt_precall')
    assert permit.source == 'live' and w.certificate() is None, 'nontransactional walks never mint'
    w.check()  # a transactional walk mints
    w.reads.clear()
    permit = cert.authorize_precall(w.db, UID, ('source',), 'stt_precall', expected_generation=7)
    assert permit.source == 'certificate' and w.reads == [TOKEN]


def test_precall_uses_a_5s_margin(w):
    w.check()
    w.now[0] = T0 + timedelta(seconds=900 - 5)
    w.reads.clear()
    assert cert.authorize_precall(w.db, UID, ('source',), 'summary_precall').source == 'certificate'
    w.now[0] = T0 + timedelta(seconds=900 - 4)
    assert cert.authorize_precall(w.db, UID, ('source',), 'summary_precall').source == 'live'


def test_stale_permit_is_checked_again_and_a_revocation_refuses(w, monkeypatch):
    w.check()
    clock = [500.0]
    monkeypatch.setattr(cert.time, 'monotonic', lambda: clock[0])
    permit = cert.authorize_precall(w.db, UID, ('source',), 'stt_precall')
    assert cert.ensure_precall(w.db, UID, ('source',), 'stt_precall', permit) is permit
    clock[0] += cert.PRECALL_MARGIN_SECONDS + 0.1
    w.db.rows[TOKEN] = {**w.db.rows[TOKEN], 'memo_token': 'c' * 32}  # fenced revocation
    w.db.rows[TOMBSTONE] = {}
    stale = count(cert.FALLBACKS, 'stt_precall', 'precall_stale')
    with pytest.raises(privacy.BatchPrivacyBlocked):
        cert.ensure_precall(w.db, UID, ('source',), 'stt_precall', permit)
    assert count(cert.FALLBACKS, 'stt_precall', 'precall_stale') == stale + 1


def test_precall_shadow_lets_the_live_walk_decide(w, monkeypatch):
    w.check()
    w.db.rows[TOMBSTONE] = {}  # unfenced change: certificate still matches
    monkeypatch.setenv('BPP_CERT_MODE', 'shadow')
    unsafe = count(cert.DECISIONS, 'stt_precall', 'shadow', 'cert_allow_full_deny')
    with pytest.raises(privacy.BatchPrivacyBlocked):
        cert.authorize_precall(w.db, UID, ('source',), 'stt_precall')
    assert count(cert.DECISIONS, 'stt_precall', 'shadow', 'cert_allow_full_deny') == unsafe + 1


def test_transactional_site_is_not_a_precall_site(w):
    assert cert.authorize_precall(w.db, UID, ('source',), 'store_post_intake').source == 'off'


@pytest.mark.parametrize(
    'config',
    [
        'cloud_run_gmp_sidecar.yaml',
        'cloud_run_gmp_sync.yaml',
        'cloud_run_gmp_backend_sync.yaml',
        'cloud_run_gmp_projection_pump.yaml',
    ],
)
def test_cloud_run_scrapes_keep_the_certificate_metrics(config):
    import re
    from pathlib import Path

    text = (Path(__file__).resolve().parents[2] / 'deploy' / config).read_text()
    (line,) = [line for line in text.splitlines() if 'privacy_ttl_cache_disabled' in line]
    pattern = line.split('regex:', 1)[1].strip().strip("'")
    for name in (
        'bpp_cert_decision_total',
        'bpp_cert_fallback_total',
        'bpp_cert_hit_total',
        'bpp_cert_mint_total',
        'bpp_cert_global_epoch_fetch_total',
        'bpp_cert_global_epoch_state',
        'bpp_cert_mode',
    ):
        assert re.fullmatch(pattern, name), (config, name)


def test_epoch_operator_script_requires_a_reason_and_dry_runs_by_default():
    from unittest.mock import MagicMock

    from scripts import bpp_cert_epoch as ops

    client = MagicMock()
    with pytest.raises(SystemExit):
        ops.run(client, 'freeze', ' ', apply=True)
    plan = ops.run(client, 'restore', 'drill', apply=False)
    assert plan == {'action': 'restore', 'fields': ['frozen', 'reason', 'value'], 'applied': False}
    reference = client.collection.return_value.document.return_value
    assert not reference.create.called and not reference.update.called and not reference.get.called
