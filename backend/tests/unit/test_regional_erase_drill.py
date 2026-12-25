"""Regional hold/erasure drill (scripts/regional_erase_drill.py), hermetic.

Fake versioned buckets and a fake hold stand in for GCS and Firestore. Each
broken eraser below is a real failure class the live drill must catch: a purge
that ignores the hold, a delete that leaves a noncurrent generation on a
versioned bucket, and an owner prefix without its trailing slash.
"""

import json

import pytest

from scripts import regional_erase_drill as drill

TENANT = 'erase-drill-20261219-a'
# Shares the tenant's prefix on purpose: an unbounded owner prefix reaches it.
CONTROL = 'erase-drill-20261219-a-ctl'


class HoldActive(RuntimeError):
    pass


class Gone(RuntimeError):
    pass


class Blob:
    def __init__(self, name, generation):
        self.name, self.generation, self.live = name, generation, True


class Bucket:
    def __init__(self):
        self.blobs = []
        self.next_generation = 1

    def write(self, name):
        for blob in self.blobs:
            if blob.name == name:
                blob.live = False
        self.blobs.append(Blob(name, self.next_generation))
        self.next_generation += 1

    def list_blobs(self, *, prefix, versions=False):
        return [blob for blob in self.blobs if blob.name.startswith(prefix) and (versions or blob.live)]

    def has(self, name):
        return any(blob.name == name and blob.live for blob in self.blobs)


class Client:
    def __init__(self, names):
        self.buckets = {name: Bucket() for name in names}

    def bucket(self, name):
        return self.buckets[name]


class FakeOps:
    """Erasure honoring the hold, all generations and exact owner prefixes unless told otherwise."""

    private, regional = 'private', 'regional'

    def __init__(
        self,
        *,
        ignores_hold=False,
        account_live_only=False,
        unbounded_prefix=False,
        account_skips_regional=False,
        fail_seed=False,
    ):
        self.store = Client(self.buckets)
        self.holds, self.route_rows, self.users = set(), {}, set()
        self.ignores_hold, self.account_live_only = ignores_hold, account_live_only
        self.unbounded_prefix, self.account_skips_regional = unbounded_prefix, account_skips_regional
        self.fail_seed = fail_seed

    @property
    def buckets(self):
        return (self.private, self.regional)

    def client(self):
        return self.store

    def routes(self, uid):
        return sorted(self.route_rows.get(uid, ()))

    def user_exists(self, uid):
        return uid in self.users

    def account_targets(self, uid):
        archive = [(name, f'{prefix}/{uid}/') for name in self.buckets for prefix in drill.OWNER_PREFIXES]
        return archive + [(self.private, f'chunks/{uid}/'), (self.private, f'audio/{uid}/')]

    def hold_active(self, uid):
        return uid in self.holds

    def seed(self, uid, seeded, *, private_original):
        writes = []
        for position, cid in enumerate(seeded.conversation_ids):
            writes += [
                (self.regional, f'record-wal/{uid}/{cid}/f0/a.bin', cid),
                (self.regional, f'raw-live/{uid}/{cid}/0/0/root/0/b.bin', cid),
                (self.regional, f'audio-outbox/{uid}/{cid}/0/0/root/0/c.bin', cid),
            ]
            if private_original and position == 0:
                writes.append((self.private, f'record-wal/{uid}/{cid}/f1/d.bin', cid))
        for index, (bucket, name, cid) in enumerate(writes):
            if self.fail_seed and index == 2:
                raise OSError('synthetic write failure')
            self.store.bucket(bucket).write(name)
            if name.startswith('raw-live/'):
                self.route_rows.setdefault(uid, set()).add(cid)
            seeded.playback.append(lambda bucket=bucket, name=name: self._play(bucket, name))
        seeded.versions = drill.owner_versions(self.store, self.buckets, uid)

    def _play(self, bucket, name):
        if not self.store.bucket(bucket).has(name):
            raise Gone(name)
        return b'audio'

    def place_hold(self, uid, active):
        (self.holds.add if active else self.holds.discard)(uid)

    def _purge(self, prefix_of, only=None, live_only=False):
        for name in only or self.buckets:
            bucket = self.store.bucket(name)
            for prefix in drill.OWNER_PREFIXES:
                for blob in bucket.list_blobs(prefix=prefix_of(prefix), versions=True):
                    if live_only:
                        blob.live = False  # a generation-less delete on a versioned bucket
                    else:
                        bucket.blobs.remove(blob)

    def _gate(self, uid):
        if uid in self.holds:
            if self.ignores_hold:
                self._purge(lambda prefix: f'{prefix}/{uid}/', only=(self.regional,))
            raise HoldActive(uid)

    def erase_conversation(self, uid, cid):
        self._gate(uid)
        self._purge(lambda prefix: f'{prefix}/{uid}/{cid}/')
        self.route_rows.get(uid, set()).discard(cid)

    def erase_account(self, uid):
        self._gate(uid)
        self._purge(
            lambda prefix: f'{prefix}/{uid}' + ('' if self.unbounded_prefix else '/'),
            only=(self.private,) if self.account_skips_regional else None,
            live_only=self.account_live_only,
        )

    def is_hold_refusal(self, error):
        return isinstance(error, HoldActive)

    def is_gone(self, error):
        return isinstance(error, Gone)


@pytest.fixture
def approved(monkeypatch):
    monkeypatch.setenv(drill.APPROVAL_ENV, '1')


def _all_versions(ops):
    return {(name, blob.name) for name in ops.buckets for blob in ops.store.bucket(name).blobs}


# --------------------------------------------------------------------------- tenant guard


def test_tenant_guard_accepts_two_distinct_drill_owners(approved):
    assert drill.approved_owners(TENANT, CONTROL) == (TENANT, CONTROL)


@pytest.mark.parametrize(
    'tenant,control',
    [
        ('real-user-uid', CONTROL),
        (TENANT, 'real-user-uid'),
        (TENANT, TENANT),
        ('erase-drill-x', CONTROL),
        (None, CONTROL),
    ],
)
def test_tenant_guard_refuses_any_non_drill_owner(approved, tenant, control):
    with pytest.raises(drill.DrillRefused):
        drill.approved_owners(tenant, control)


def test_tenant_guard_requires_the_approval_env(monkeypatch):
    monkeypatch.delenv(drill.APPROVAL_ENV, raising=False)
    with pytest.raises(drill.DrillRefused, match=drill.APPROVAL_ENV):
        drill.approved_owners(TENANT, CONTROL)


def test_unapproved_cli_touches_nothing(monkeypatch, capsys):
    monkeypatch.delenv(drill.APPROVAL_ENV, raising=False)
    monkeypatch.setattr(drill, 'Ops', lambda: pytest.fail('storage was reached without approval'))
    assert drill.main(['run', '--tenant', TENANT, '--control', CONTROL]) == 2
    assert json.loads(capsys.readouterr().out)['event'] == 'regional_drill_refused'


@pytest.mark.parametrize(
    'bucket,name',
    [
        ('regional', f'record-wal/{TENANT}/old/f/a.bin'),
        # Legacy audio outside the archive prefixes: the account sweep would delete it.
        ('private', f'chunks/{TENANT}/old/1.bin'),
        ('private', f'audio/{CONTROL}/old/1.bin'),
    ],
)
def test_owner_with_any_account_wipe_object_is_refused_before_any_write(approved, bucket, name):
    ops = FakeOps()
    ops.store.bucket(bucket).write(name)
    with pytest.raises(drill.DrillRefused, match='preflight'):
        drill.run(ops, TENANT, CONTROL)
    assert _all_versions(ops) == {(bucket, name)}


def test_owner_with_a_user_document_is_refused(approved):
    ops = FakeOps()
    ops.users.add(TENANT)
    with pytest.raises(drill.DrillRefused, match='user document'):
        drill.run(ops, TENANT, CONTROL)
    assert _all_versions(ops) == set()


# --------------------------------------------------------------------------- full drill


def test_honest_erasure_passes_and_leaves_nothing_behind(approved):
    ops = FakeOps()
    receipt = drill.run(ops, TENANT, CONTROL)
    assert receipt['verdict'] == 'PASS', receipt['problems']
    assert receipt['steps']['held']['erasure'] == 'pending'
    assert receipt['steps']['seed'] == {'tenant_versions': 7, 'control_versions': 3, 'problems': []}
    assert _all_versions(ops) == set() and not ops.holds
    assert json.loads(json.dumps(receipt))['tenant'] == TENANT


# --------------------------------------------------------------------------- hold survives


def test_hold_survives_assertion_fails_an_eraser_that_ignores_the_hold(approved):
    receipt = drill.run(FakeOps(ignores_hold=True), TENANT, CONTROL)
    assert receipt['verdict'] == 'FAIL'
    held = receipt['steps']['held']
    assert held['erasure'] == 'not pending'
    assert any(problem.startswith('held version erased: gs://regional/') for problem in held['problems'])


def test_hold_survivor_failures_names_each_missing_version():
    seeded = {('regional', 'raw-live/u/c/a', 3), ('private', 'record-wal/u/c/b', 4)}
    assert drill.hold_survivor_failures(seeded, seeded) == []
    assert drill.hold_survivor_failures(seeded, {('private', 'record-wal/u/c/b', 4)}) == [
        'held version erased: gs://regional/raw-live/u/c/a#3'
    ]


# --------------------------------------------------------------------------- zero versions


def test_zero_versions_assertion_fails_a_noncurrent_generation(approved):
    receipt = drill.run(FakeOps(account_live_only=True), TENANT, CONTROL)
    assert receipt['verdict'] == 'FAIL'
    problems = receipt['steps']['account_erased']['problems']
    assert any(problem.startswith('version survived erasure:') for problem in problems)


def test_zero_versions_assertion_isolates_an_account_sweep_that_skips_the_regional_bucket(approved):
    """The conversation eraser must not mask the account sweep (panel F2)."""
    receipt = drill.run(FakeOps(account_skips_regional=True), TENANT, CONTROL)
    assert receipt['verdict'] == 'FAIL'
    assert receipt['steps']['conversation_erased'] == {'problems': []}
    problems = receipt['steps']['account_erased']['problems']
    assert problems and all('gs://regional/' in problem for problem in problems if 'survived' in problem)


def test_owner_versions_lists_noncurrent_generations_in_both_buckets():
    client = Client(('private', 'regional'))
    client.bucket('regional').write(f'raw-live/{TENANT}/c/a')
    client.bucket('regional').write(f'raw-live/{TENANT}/c/a')  # first becomes noncurrent
    client.bucket('private').write(f'record-wal/{TENANT}/c/b')
    client.bucket('private').write(f'record-wal/{CONTROL}/c/b')
    assert drill.owner_versions(client, ('private', 'regional'), TENANT) == {
        ('regional', f'raw-live/{TENANT}/c/a', 1),
        ('regional', f'raw-live/{TENANT}/c/a', 2),
        ('private', f'record-wal/{TENANT}/c/b', 1),
    }


# --------------------------------------------------------------------------- control intact


def test_control_intact_assertion_fails_an_unbounded_owner_prefix(approved):
    receipt = drill.run(FakeOps(unbounded_prefix=True), TENANT, CONTROL)
    assert receipt['verdict'] == 'FAIL'
    assert any(problem.startswith('control version lost:') for problem in receipt['steps']['control']['problems'])


def test_control_intact_failures_reports_lost_and_unexpected_versions():
    seeded = {('regional', 'raw-live/c/x/a', 1)}
    assert drill.control_intact_failures(seeded, seeded) == []
    assert drill.control_intact_failures(seeded, {('regional', 'raw-live/c/x/a', 2)}) == [
        'control version lost: gs://regional/raw-live/c/x/a#1',
        'control version unexpected: gs://regional/raw-live/c/x/a#2',
    ]


# --------------------------------------------------------------------------- coverage and cleanup


def test_coverage_fails_when_the_writers_never_reached_the_regional_bucket():
    seeded = {('private', 'record-wal/u/c/a', 1)}
    wanted = [('regional', 'record-wal'), ('regional', 'raw-live'), ('private', 'record-wal')]
    assert drill.coverage_failures(seeded, wanted, 'conversation') == [
        'no record-wal object in regional for the conversation',
        'no raw-live object in regional for the conversation',
    ]


def test_conversation_scope_failures_catch_survivors_and_overreach():
    seeded = {('regional', 'raw-live/u/c1/a', 1), ('regional', 'raw-live/u/c2/b', 2)}
    assert drill.conversation_scope_failures(seeded, {('regional', 'raw-live/u/c2/b', 2)}, 'c1', 'c2') == []
    assert drill.conversation_scope_failures(seeded, {('regional', 'raw-live/u/c1/a', 1)}, 'c1', 'c2') == [
        'version survived conversation erasure: gs://regional/raw-live/u/c1/a#1',
        'conversation erasure reached the account-only conversation',
    ]


def test_aborted_seed_fails_and_still_erases_partial_writes(approved):
    ops = FakeOps(fail_seed=True)
    receipt = drill.run(ops, TENANT, CONTROL)
    assert receipt['verdict'] == 'FAIL'
    assert receipt['problems'][0] == 'drill aborted: OSError: synthetic write failure'
    assert receipt['steps']['cleanup'] == {'problems': []}
    assert _all_versions(ops) == set() and not ops.holds


def test_live_ops_bind_to_the_serving_writers_and_erasers():
    """The live drill is only as good as its bindings: a rename here must fail CI, not the prod run."""
    import importlib

    bindings = {
        'config.record_wal_storage': ('new_record_wal_route', 'canonical_regional_bucket', 'private_archive_bucket'),
        'utils.other.storage': (
            'owner_storage_targets',
            'archive_record_wal_bytes',
            'delete_privacy_conversation_audio',
            'delete_all_user_storage_objects',
        ),
        'utils.other.local_storage': ('create_storage_client',),
        'utils.other.audio_outbox': ('commit_pcm', 'read_pcm'),
        'utils.batch_pipeline.record_wal_erasure': ('purge_record_wal_owner',),
        'database.legal_holds': (
            'place_legal_hold',
            'read_legal_hold',
            'destructive_operation_gate',
            'LegalHoldActive',
        ),
        'database.raw_live_routes': ('route_collection',),
    }
    for module, names in bindings.items():
        loaded = importlib.import_module(module)
        assert [name for name in names if not hasattr(loaded, name)] == [], module
