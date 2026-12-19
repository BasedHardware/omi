"""SCA-3508 L1: per-socket, allow-only live privacy lease certified by one token read per operation."""

import asyncio
import functools
import os
from datetime import datetime, timezone

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

import pytest  # noqa: E402

from database import live_privacy_lease as lease_mod  # noqa: E402
from database import privacy_global_epoch  # noqa: E402
from utils.other import live_privacy_socket  # noqa: E402
from database.batch_pipeline_privacy import PRIVACY_COLLECTION, privacy_owner_key  # noqa: E402
from database.live_privacy_lease import DECISIONS, SocketLease, consult  # noqa: E402

UID = 'owner-1'
TOKEN_A = 'a' * 32
TOKEN_B = 'b' * 32


class Snapshot:
    def __init__(self, data, update_time):
        self.exists = data is not None
        self._data = dict(data) if data is not None else None
        self.update_time = update_time

    def to_dict(self):
        return dict(self._data) if self._data is not None else None


class Ref:
    def __init__(self, client, path):
        self.client, self.path = client, path

    def document(self, name):
        return Ref(self.client, f'{self.path}/{name}')

    def get(self, **_kwargs):
        self.client.reads.append(self.path)
        if self.path in self.client.failing:
            raise RuntimeError('unavailable')
        return Snapshot(self.client.docs.get(self.path), self.client.update_times.get(self.path))


class Client:
    project = 'p'
    _database = '(default)'

    def __init__(self):
        self.reads = []
        self.failing = set()
        self.docs = {
            f'{PRIVACY_COLLECTION}/{privacy_owner_key(UID)}': {
                'memo_token': TOKEN_A,
                'memo_schema': 1,
                'generation': 3,
                'blocked': False,
                'purging': False,
            },
            'batch_pipeline_privacy_global/epoch': {'value': 'epoch-1', 'frozen': False},
        }
        self.update_times = {
            f'{PRIVACY_COLLECTION}/{privacy_owner_key(UID)}': datetime(2026, 12, 3, tzinfo=timezone.utc)
        }

    def collection(self, name):
        return Ref(self, name)

    def token_reads(self):
        return sum(1 for path in self.reads if path.startswith(PRIVACY_COLLECTION + '/'))

    def rotate(self, token=TOKEN_B):
        path = f'{PRIVACY_COLLECTION}/{privacy_owner_key(UID)}'
        self.docs[path] = {**self.docs[path], 'memo_token': token}
        self.update_times[path] = datetime(2026, 12, 3, 0, 1, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv('LIVE_PRIVACY_LEASE', 'on')
    monkeypatch.setenv('LIVE_PRIVACY_LEASE_SERVE_PERCENT', '100')
    monkeypatch.delenv('LIVE_PRIVACY_LEASE_TOMBSTONES', raising=False)
    privacy_global_epoch.reset_for_tests()
    clock = [1000.0]
    monkeypatch.setattr(live_privacy_socket, 'clock', lambda: clock[0])
    monkeypatch.setattr(privacy_global_epoch, '_clock', lambda: clock[0])
    return clock


def count(site, outcome):
    return DECISIONS.labels(site, outcome)._value.get()


class Live:
    def __init__(self, allow=True):
        self.allow = allow
        self.calls = 0

    def __call__(self):
        self.calls += 1
        if isinstance(self.allow, BaseException):
            raise self.allow
        return self.allow


def check(lease, client, live, *, op='listen_archive_pack', key='external', site='external_write_fence', **kwargs):
    with lease.operation(op):
        return consult(site, UID, client, key, live, **kwargs)


def test_outside_an_operation_is_exactly_live():
    client, live = Client(), Live()
    for _ in range(3):
        assert consult('external_write_fence', UID, client, 'external', live) is True
    assert live.calls == 3
    assert client.reads == []


@pytest.mark.parametrize('value', ['off', '', 'serve', 'true', 'ON-ish'])
def test_off_and_unknown_modes_never_read_the_token(monkeypatch, value):
    monkeypatch.setenv('LIVE_PRIVACY_LEASE', value)
    client, live, lease = Client(), Live(), SocketLease(UID)
    for _ in range(3):
        check(lease, client, live)
    assert live.calls == 3
    assert client.reads == []
    assert lease_mod.lease_mode() == 'off'


def test_on_serves_from_lease_after_one_live_fill_with_one_token_read_per_operation():
    client, live, lease = Client(), Live(), SocketLease(UID)
    hits = count('external_write_fence', 'lease_allow')
    with lease.operation('pusher_pcm_window'):
        # Two checks in one operation: one token read, first check fills.
        assert consult('external_write_fence', UID, client, 'external', live)
        assert consult('external_write_fence', UID, client, 'external', live)
    assert client.token_reads() == 1
    assert live.calls == 1
    check(lease, client, live)
    assert client.token_reads() == 2
    assert live.calls == 1
    assert count('external_write_fence', 'lease_allow') == hits + 2


def test_token_rotation_invalidates_the_lease_on_the_next_operation():
    client, live, lease = Client(), Live(), SocketLease(UID)
    check(lease, client, live)
    client.rotate()
    misses = count('external_write_fence', 'miss_token')
    check(lease, client, live)
    assert live.calls == 2
    assert count('external_write_fence', 'miss_token') == misses + 1
    check(lease, client, live)  # Refilled under the new token.
    assert live.calls == 2


@pytest.mark.parametrize('field', ['blocked', 'purging', 'memo_blocked'])
def test_blocked_or_purging_token_doc_never_accepts_or_mints(field):
    client, live, lease = Client(), Live(), SocketLease(UID)
    check(lease, client, live)
    path = f'{PRIVACY_COLLECTION}/{privacy_owner_key(UID)}'
    client.docs[path] = {**client.docs[path], field: True}
    for _ in range(2):
        check(lease, client, live)
    assert live.calls == 3


def test_missing_or_unreadable_token_reads_live_and_never_mints():
    client, live, lease = Client(), Live(), SocketLease(UID)
    client.failing.add(f'{PRIVACY_COLLECTION}/{privacy_owner_key(UID)}')
    for _ in range(2):
        check(lease, client, live)
    assert live.calls == 2
    client.failing.clear()
    del client.docs[f'{PRIVACY_COLLECTION}/{privacy_owner_key(UID)}']
    for _ in range(2):
        check(lease, client, live)
    assert live.calls == 4


@pytest.mark.parametrize('epoch', [None, {'value': 'epoch-1', 'frozen': True}, {'value': 7, 'frozen': False}])
def test_missing_frozen_or_malformed_global_epoch_never_accepts(epoch):
    client, live, lease = Client(), Live(), SocketLease(UID)
    if epoch is None:
        del client.docs['batch_pipeline_privacy_global/epoch']
    else:
        client.docs['batch_pipeline_privacy_global/epoch'] = epoch
    for _ in range(3):
        check(lease, client, live)
    assert live.calls == 3


def test_global_epoch_change_kills_the_lease_within_the_cache_window(_env):
    client, live, lease = Client(), Live(), SocketLease(UID)
    check(lease, client, live)
    client.docs['batch_pipeline_privacy_global/epoch'] = {'value': 'epoch-2', 'frozen': False}
    _env[0] += privacy_global_epoch.CACHE_SECONDS + 1
    check(lease, client, live)
    assert live.calls == 2


def test_lease_expires_at_300_seconds_and_a_hit_never_extends_it(_env):
    client, live, lease = Client(), Live(), SocketLease(UID)
    check(lease, client, live)
    _env[0] += 299
    check(lease, client, live)
    assert live.calls == 1
    _env[0] += 2  # 301 s after the token read that started the entry.
    expired = count('external_write_fence', 'miss_expired')
    check(lease, client, live)
    assert live.calls == 2
    assert count('external_write_fence', 'miss_expired') == expired + 1


def test_deny_is_never_cached_and_raises_as_today():
    client, lease = Client(), SocketLease(UID)
    deny = Live(PermissionError('blocked'))
    for _ in range(2):
        with pytest.raises(PermissionError):
            check(lease, client, deny, deny_errors=(PermissionError,))
    assert deny.calls == 2
    allow = Live()
    check(lease, client, allow)
    assert allow.calls == 1  # The denies minted nothing.


def test_running_gate_is_not_reusable():
    client, live, lease = Client(), Live(), SocketLease(UID)
    for _ in range(2):
        check(lease, client, live, reusable=lambda: False)
    assert live.calls == 2


def test_scope_is_per_key_and_per_owner():
    client, live, lease = Client(), Live(), SocketLease(UID)
    check(lease, client, live)
    check(lease, client, live, key='other')
    assert live.calls == 2
    with lease.operation('listen_archive_pack'):
        consult('external_write_fence', 'someone-else', client, 'external', live)
    assert live.calls == 3


def test_shadow_always_reads_live_and_counts_unsafe_allows(monkeypatch):
    monkeypatch.setenv('LIVE_PRIVACY_LEASE', 'shadow')
    client, lease = Client(), SocketLease(UID)
    allow = Live()
    check(lease, client, allow)
    agree = count('external_write_fence', 'lease_allow')
    check(lease, client, allow)
    assert allow.calls == 2
    assert count('external_write_fence', 'lease_allow') == agree + 1
    # An unfenced authority change (no token rotation) shows up as the gate metric.
    unsafe = count('external_write_fence', 'lease_allow_live_deny')
    with pytest.raises(PermissionError):
        check(lease, client, Live(PermissionError('blocked')), deny_errors=(PermissionError,))
    assert count('external_write_fence', 'lease_allow_live_deny') == unsafe + 1
    tombstone_unsafe = count('tombstone', 'lease_allow_live_deny')
    check(lease, client, Live(), key='tombstone:c1', site='tombstone')
    assert check(lease, client, Live(False), key='tombstone:c1', site='tombstone') is False
    assert count('tombstone', 'lease_allow_live_deny') == tombstone_unsafe + 1


def test_on_mode_outside_serve_cohort_behaves_as_shadow(monkeypatch):
    monkeypatch.setenv('LIVE_PRIVACY_LEASE_SERVE_PERCENT', '0')
    client, live, lease = Client(), Live(), SocketLease(UID)
    for _ in range(3):
        check(lease, client, live)
    assert live.calls == 3


def test_tombstones_serve_only_behind_their_own_setting(monkeypatch):
    client, live, lease = Client(), Live(), SocketLease(UID)
    kwargs = dict(key='tombstone:c1', site='tombstone')
    for _ in range(2):
        check(lease, client, live, serve_allowed=lease_mod.tombstones_serve(), **kwargs)
    assert live.calls == 2  # Default off until SCA-6041 serves: shadow only.
    monkeypatch.setenv('LIVE_PRIVACY_LEASE_TOMBSTONES', 'true')
    check(lease, client, live, serve_allowed=lease_mod.tombstones_serve(), **kwargs)
    assert live.calls == 2


def test_operation_scope_reaches_run_blocking_executor_threads():
    from utils.executors import run_blocking, storage_executor

    client, live, lease = Client(), Live(), SocketLease(UID)

    async def run():
        for _ in range(2):
            with lease.operation('pusher_upload_batch'):
                await run_blocking(storage_executor, consult, 'external_write_fence', UID, client, 'external', live)

    asyncio.run(run())
    assert live.calls == 1
    assert client.token_reads() == 2


def test_tombstone_check_consults_the_lease_only_before_a_write(monkeypatch):
    from database import conversation_tombstones

    calls = []
    monkeypatch.setattr(conversation_tombstones, 'decide', lambda *args, **kwargs: calls.append(1) or True)
    monkeypatch.setenv('LIVE_PRIVACY_LEASE_TOMBSTONES', 'true')
    client = Client()
    monkeypatch.setattr(conversation_tombstones, 'db', client)
    lease = SocketLease(UID)
    for _ in range(2):
        with lease.operation('listen_archive_pack'), lease_mod.before_write():
            assert conversation_tombstones.is_deleted(UID, 'c1') is False
    assert len(calls) == 1
    with lease.operation('listen_archive_pack'):
        assert conversation_tombstones.is_deleted(UID, 'c1') is False  # After-write re-check: live.
    assert len(calls) == 2


def test_external_write_fence_uses_the_lease_and_sees_a_fenced_revocation(monkeypatch):
    from database import legal_holds

    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{}')
    client, lease = Client(), SocketLease(UID)

    def fence():
        with lease.operation('pusher_upload_batch'):
            with legal_holds.external_write_fence(UID, firestore_client=client):
                pass

    def authority_reads():
        return sum(1 for path in client.reads if path.startswith(('account_deletions/', 'legal_hold_deletion_gates/')))

    fence()
    assert authority_reads() == 2
    fence()
    assert authority_reads() == 2  # Served by the lease after one token read.
    # A fenced marker write rotates the token in the same commit.
    client.docs[f'account_deletions/{UID}'] = {'wipe_status': 'pending'}
    client.rotate()
    with pytest.raises(legal_holds.DestructiveOperationInProgress):
        fence()
    assert authority_reads() == 3  # The marker denied before the gate read.


def test_transactional_external_write_fence_never_consults_the_lease(monkeypatch):
    from database import legal_holds

    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{}')
    client, lease = Client(), SocketLease(UID)
    transaction = object()
    for _ in range(2):
        with lease.operation('pusher_upload_batch'):
            with legal_holds.external_write_fence(UID, firestore_client=client, transaction=transaction):
                pass
    assert client.token_reads() == 0
    assert sum(1 for path in client.reads if path.startswith('account_deletions/')) == 2


def test_a_check_after_the_reuse_window_reads_the_token_again(_env):
    client, live, lease = Client(), Live(), SocketLease(UID)
    check(lease, client, live)
    with lease.operation('pusher_upload_batch'):
        consult('external_write_fence', UID, client, 'external', live)
        assert client.token_reads() == 2
        _env[0] += lease_mod.CERTIFICATE_REUSE_SECONDS + 0.5  # A slow upload or retry loop.
        client.rotate()  # A fenced revocation lands mid-operation.
        consult('external_write_fence', UID, client, 'external', live)
    assert client.token_reads() == 3
    assert live.calls == 2  # The retry saw the rotation and read live.


def test_a_token_read_slower_than_the_reuse_window_never_serves_or_mints(_env, monkeypatch):
    # Panel F1: the read may have observed the token before a revocation committed mid-flight.
    client, live, lease = Client(), Live(), SocketLease(UID)
    check(lease, client, live)  # Mints the entry.
    assert live.calls == 1
    slow = [True]
    real_get = Ref.get

    def get(self, **kwargs):
        if slow[0] and self.path.startswith(PRIVACY_COLLECTION + '/'):
            _env[0] += lease_mod.CERTIFICATE_REUSE_SECONDS + 1
        return real_get(self, **kwargs)

    monkeypatch.setattr(Ref, 'get', get)
    before = count('external_write_fence', 'miss_unavailable')
    check(lease, client, live)
    assert live.calls == 2  # Read live, not served from the matching entry.
    assert count('external_write_fence', 'miss_unavailable') == before + 1
    slow[0] = False
    check(lease, client, live)
    assert live.calls == 2  # A prompt token read serves again: the slow read minted nothing new.


def test_shadow_scope_is_per_operation_and_exact_conversation(monkeypatch):
    monkeypatch.setenv('LIVE_PRIVACY_LEASE', 'shadow')
    client, live, lease = Client(), Live(), SocketLease(UID)
    scope = count('tombstone', 'miss_scope')
    hit = count('tombstone', 'lease_allow')
    with lease.operation('listen_archive_pack'):
        consult('tombstone', UID, client, 'tombstone:conv-1', live)
        consult('tombstone', UID, client, 'tombstone:conv-1', live)
    assert client.token_reads() == 1
    with lease.operation('listen_archive_pack'):
        consult('tombstone', UID, client, 'tombstone:conv-2', live)  # Another conversation: not covered.
        consult('tombstone', UID, client, 'tombstone:conv-10', live)
    assert client.token_reads() == 2
    assert count('tombstone', 'miss_scope') == scope + 2
    assert count('tombstone', 'lease_allow') == hit + 1
    assert live.calls == 4  # Shadow: live decides every check.
    other = SocketLease(UID)  # Another socket for the same owner shares nothing.
    misses = count('tombstone', 'miss_empty')
    with other.operation('listen_archive_pack'):
        consult('tombstone', UID, client, 'tombstone:conv-1', live)
    assert count('tombstone', 'miss_empty') == misses + 1


def test_live_fallback_while_epoch_is_missing_mints_nothing(_env):
    client, live, lease = Client(), Live(), SocketLease(UID)
    epoch = client.docs.pop('batch_pipeline_privacy_global/epoch')
    for _ in range(2):
        check(lease, client, live)
    client.docs['batch_pipeline_privacy_global/epoch'] = epoch
    _env[0] += privacy_global_epoch.CACHE_SECONDS + 1
    empty = count('external_write_fence', 'miss_empty')
    check(lease, client, live)
    assert count('external_write_fence', 'miss_empty') == empty + 1
    assert live.calls == 3


def test_unreadable_epoch_blocks_reuse_for_a_short_window_then_retries(_env):
    client, live, lease = Client(), Live(), SocketLease(UID)
    check(lease, client, live)
    _env[0] += privacy_global_epoch.CACHE_SECONDS + 1
    client.failing.add('batch_pipeline_privacy_global/epoch')
    check(lease, client, live)
    assert live.calls == 2
    client.failing.clear()
    _env[0] += privacy_global_epoch.UNREADABLE_SECONDS + 0.1
    check(lease, client, live)
    assert live.calls == 2  # Same epoch value again: the entry minted before is still valid.


def test_missing_epoch_costs_no_token_read():
    client, live, lease = Client(), Live(), SocketLease(UID)
    del client.docs['batch_pipeline_privacy_global/epoch']
    for _ in range(3):
        check(lease, client, live)
    assert client.token_reads() == 0  # Dark epoch: certify stops before the owner token.
    assert live.calls == 3


def test_stalled_pre_freeze_epoch_read_cannot_overwrite_a_newer_frozen_read(monkeypatch):
    client = Client()
    real = privacy_global_epoch.read_epoch
    plane = '["p","(default)"]'
    nested = []

    def stalled_read(c):
        value = real(c)  # Reads the old, unfrozen epoch, then stalls.
        if not nested:
            nested.append(1)
            # Meanwhile the operator freezes, and another operation reads the frozen document.
            client.docs['batch_pipeline_privacy_global/epoch'] = {'value': 'epoch-2', 'frozen': True}
            assert privacy_global_epoch.current(c, plane) is None
            assert privacy_global_epoch.REUSE_ALLOWED_UNTIL._value.get() > 0  # The stalled read still counts.
        return value

    monkeypatch.setattr(privacy_global_epoch, 'read_epoch', stalled_read)
    assert privacy_global_epoch.current(client, plane) is None  # The stale reply is discarded.
    assert privacy_global_epoch.current(client, plane) is None  # And the frozen result stays cached.
    assert privacy_global_epoch.REUSE_ALLOWED_UNTIL._value.get() == 0


def test_epoch_reply_that_lands_after_its_window_never_authorizes(_env, monkeypatch):
    client = Client()
    real = privacy_global_epoch.read_epoch

    def slow_read(c):
        _env[0] += privacy_global_epoch.CACHE_SECONDS + 1
        return real(c)

    monkeypatch.setattr(privacy_global_epoch, 'read_epoch', slow_read)
    assert privacy_global_epoch.current(client, 'plane') is None


def test_revocation_inside_the_reuse_window_is_caught_by_deleting_the_exact_generation(_env, monkeypatch):
    """Panel 01a239ee-614a: a tombstone landing inside CERTIFICATE_REUSE_SECONDS lets one write
    start; the always-live post-write re-check deletes exactly the generation that write created."""
    from contextlib import nullcontext
    from types import SimpleNamespace

    from database import conversation_tombstones
    from utils.other import audio_packs, storage

    monkeypatch.setenv('LIVE_PRIVACY_LEASE_TOMBSTONES', 'true')
    state = {'deleted': False, 'live_checks': 0}

    def decide(*_args, **_kwargs):
        state['live_checks'] += 1
        return not state['deleted']

    client = Client()
    monkeypatch.setattr(conversation_tombstones, 'decide', decide)
    monkeypatch.setattr(conversation_tombstones, 'db', client)

    class Blob:
        generations = iter(range(101, 200))

        def __init__(self, name):
            self.name, self.metadata, self.generation, self.deleted = name, {}, None, []

        def upload_from_string(self, *_args, **kwargs):
            assert kwargs['if_generation_match'] == 0
            self.generation = next(self.generations)

        def delete(self, **kwargs):
            self.deleted.append(kwargs['if_generation_match'])

    blobs = {}
    bucket = SimpleNamespace(blob=lambda name: blobs.setdefault(name, Blob(name)))
    monkeypatch.setattr(storage, '_get_storage_client', lambda: SimpleNamespace(bucket=lambda _name: bucket))
    monkeypatch.setattr(storage, 'owner_storage_write_gate', lambda *_args: nullcontext())
    monkeypatch.setattr(storage, 'invalidate_pack_index', lambda *_args: None)
    metadata = {'custody_schema': 'audio_custody_v1', 'conversation_id': 'c1'}

    def write(raw):
        return storage.archive_capture_bytes(UID, raw, 'raw-live', 'c1/0', metadata, data_protection_level='standard')

    lease = SocketLease(UID)
    with lease.operation('listen_archive_pack'):
        first = write(b'first')  # Pre-write check reads live and mints; the post-write re-check is live.
        assert state['live_checks'] == 2 and blobs[first].deleted == []
        # A fenced tombstone write lands inside this operation's reuse window: it rotates the token,
        # but the operation's certificate is still inside CERTIFICATE_REUSE_SECONDS.
        state['deleted'] = True
        client.rotate()
        _env[0] += lease_mod.CERTIFICATE_REUSE_SECONDS - 0.5
        with pytest.raises(audio_packs.CaptureDeleted):
            write(b'second')
    second = next(blob for blob in blobs.values() if blob.name != first)
    assert state['live_checks'] == 3  # The pre-write check was served; only the re-check read live.
    assert second.deleted == [second.generation]  # Exactly the generation this write created.
    assert blobs[first].deleted == []


PINNED_UNTIL_ACTIVATION = {
    # K-064 (David STOP 2026-12-18 / SCA-9888): shadow disabled on GKE backend-listen & pusher to stop zombie Firestore reads.
    'LIVE_PRIVACY_LEASE': 'off',
    'LIVE_PRIVACY_LEASE_SERVE_PERCENT': '0',
    # Tombstone reuse stays off until SCA-6041 (Go token rotation) serves in every Go writer.
    'LIVE_PRIVACY_LEASE_TOMBSTONES': 'false',
    # Found-status caching ships off; activation needs its own readback plan (goal owner, 2026-12-03).
    'DELETION_MARKER_FOUND_CACHE': 'false',
}


@functools.cache
def _manifest(path):
    """Parsed once per file and shared by the manifest tests; libyaml keeps them under the fast-unit CPU cap."""
    import yaml

    return yaml.load(path.read_text(), Loader=getattr(yaml, 'CSafeLoader', yaml.SafeLoader))


def test_deploy_manifests_pin_shadow_and_ship_reuse_off():
    from pathlib import Path

    backend = Path(__file__).resolve().parents[2]
    seen: dict[str, list] = {name: [] for name in PINNED_UNTIL_ACTIVATION}

    def walk(node, path):
        if isinstance(node, dict):
            for key, value in node.items():
                if key in PINNED_UNTIL_ACTIVATION:
                    seen[key].append((path, value['value'] if isinstance(value, dict) else value))
                walk(value, path + (key,))
        elif isinstance(node, list):
            for item in node:
                if isinstance(item, dict) and item.get('name') in PINNED_UNTIL_ACTIVATION:
                    seen[item['name']].append((path, item.get('value')))
                walk(item, path)

    walk(_manifest(backend / 'deploy/runtime_env.yaml'), ('runtime_env',))
    for chart in sorted((backend / 'charts').glob('*/*_values.yaml')):
        walk(_manifest(chart), (chart.name,))

    for name, expected in PINNED_UNTIL_ACTIVATION.items():
        assert seen[name], name
        assert {value for _path, value in seen[name]} == {expected}, (name, seen[name])
    charts = {path[0] for path, _value in seen['LIVE_PRIVACY_LEASE'] if path[0].endswith('_values.yaml')}
    assert charts == {
        'dev_omi_backend_listen_values.yaml',
        'prod_omi_backend_listen_values.yaml',
        'dev_omi_pusher_values.yaml',
        'prod_omi_pusher_values.yaml',
    }


def test_every_env_that_enables_the_marker_cache_declares_found_status_caching_off():
    # Production Pusher applies its unset default at startup. Other processes
    # that enable deletion_marker_cache must declare the found-status switch off.
    import json
    from pathlib import Path

    backend = Path(__file__).resolve().parents[2]
    checked, missing = [], []

    def value_of(entry):
        return entry.get('value') if isinstance(entry, dict) else entry

    def check_env(env, where):
        levers = value_of(env.get('FIRESTORE_READ_LEVERS'))
        if not isinstance(levers, str) or not json.loads(levers).get('deletion_marker_cache'):
            return
        checked.append(where)
        if where in {
            ('prod_omi_pusher_values.yaml', 'env'),
            ('runtime_env', 'environments', 'prod', 'gke', 'pusher', 'env'),
        }:
            assert 'DELETION_MARKER_FOUND_CACHE' not in env
            return
        if value_of(env.get('DELETION_MARKER_FOUND_CACHE')) != 'false':
            missing.append(where)

    def walk(node, path):
        if isinstance(node, dict):
            if 'FIRESTORE_READ_LEVERS' in node:
                check_env(node, path)
            for key, value in node.items():
                walk(value, path + (key,))
        elif isinstance(node, list):
            named = {item['name']: item for item in node if isinstance(item, dict) and 'name' in item}
            if 'FIRESTORE_READ_LEVERS' in named:
                check_env(named, path)
            for item in node:
                walk(item, path)

    walk(_manifest(backend / 'deploy/runtime_env.yaml'), ('runtime_env',))
    for chart in sorted((backend / 'charts').glob('*/*_values.yaml')):
        walk(_manifest(chart), (chart.name,))

    assert len(checked) >= 10, checked
    assert missing == []
