"""A legal hold keeps chat voice messages and import archives; everyone else's are erased as before.

The bucket below keeps versions and applies the live `daysSinceCustomTime: 0` rule. On 2026-12-24 that pair had erased
38 chat recordings of held accounts: the app hid each file after 8 minutes, and the rule erased the hidden version.
"""

import argparse
from contextvars import Context
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

from google.api_core.exceptions import Forbidden, NotFound, PermissionDenied, PreconditionFailed, ServiceUnavailable
import pytest

from database import legal_holds, support_actions
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils.observability.held_content import TEMPORARY_FILES
from utils.other import storage, temporary_files
from utils.support import holds

CHAT, ARCHIVE = '/tmp/owner_voice.wav', 'imports/owner/job.zip'
HELD = Forbidden('held', errors=[{'reason': 'objectUnderActiveHold'}])


class Version:
    def __init__(self, generation, custom_time):
        self.generation, self.custom_time = generation, custom_time
        self.metageneration, self.temporary_hold, self.metadata, self.time_deleted = 1, False, {}, None


class Bucket:
    name = holds.DEFAULT_SYNCING_LOCAL_BUCKET

    def __init__(self):
        self.files, self.refuse_patch, self.on_upload, self.on_patch = {}, None, lambda: None, lambda: None

    def blob(self, name):
        return Blob(self, name)

    def live(self, name):
        found = [v for v in self.files.get(name, []) if v.time_deleted is None]
        if not found:
            raise NotFound(name)
        return found[0]

    def rule(self, days):
        """The live lifecycle rule: it hides a current file, erases a hidden one, and skips a held one."""
        for day in range(days):
            now = datetime.now(timezone.utc) + timedelta(days=day + 1)
            for name, versions in self.files.items():
                for version in list(versions):
                    if version.temporary_hold or not version.custom_time or version.custom_time > now:
                        continue
                    if version.time_deleted is None:
                        version.time_deleted = now
                    else:
                        versions.remove(version)

    def stored(self, name):
        return self.files.get(name, [])


class Blob:
    size = 10

    def __init__(self, bucket, name, version=None):
        self.bucket, self.name, self.custom_time = bucket, name, None
        self.generation = self.metageneration = self.temporary_hold = self.metadata = self.time_deleted = None
        if version:
            self._load(version)

    def _load(self, version):
        self.__dict__.update(vars(version), metadata=dict(version.metadata) or None)

    def upload_from_filename(self, _path):
        versions = self.bucket.files.setdefault(self.name, [])
        for live in (v for v in versions if v.time_deleted is None):
            if live.temporary_hold:
                raise HELD
            live.time_deleted = datetime.now(timezone.utc)
        version = Version(len(versions) + 1, self.custom_time)
        versions.append(version)
        self.bucket.on_upload()
        self._load(version)

    def reload(self, timeout=None, retry=None):
        self._load(self.bucket.live(self.name))

    def patch(self, if_metageneration_match=None, timeout=None, retry=None):
        self.bucket.on_patch()
        if self.bucket.refuse_patch:
            raise self.bucket.refuse_patch
        version = next(v for v in self.bucket.stored(self.name) if v.generation == self.generation)
        if if_metageneration_match not in (None, version.metageneration):
            raise PreconditionFailed('metageneration')
        kept = {key: value for key, value in {**version.metadata, **(self.metadata or {})}.items() if value is not None}
        version.metadata, version.temporary_hold = kept, bool(self.temporary_hold)
        version.custom_time, version.metageneration = self.custom_time, version.metageneration + 1
        self._load(version)

    def delete(self, if_generation_match, if_metageneration_match, timeout, retry):
        version = self.bucket.live(self.name)
        if (version.generation, version.metageneration) != (if_generation_match, if_metageneration_match):
            raise PreconditionFailed('changed')
        if version.temporary_hold:
            raise HELD
        self.bucket.files[self.name].remove(version)


class Client:
    def __init__(self, bucket):
        self.gcs = bucket

    def bucket(self, _name):
        return self.gcs

    def list_blobs(self, bucket, prefix, page_size=None, versions=False):
        if bucket != self.gcs.name:
            return []
        rows = [(name, v) for name, all_ in self.gcs.files.items() if name.startswith(prefix) for v in all_]
        return [Blob(self.gcs, name, v) for name, v in rows if versions or v.time_deleted is None]


@pytest.fixture
def world(monkeypatch):
    authority, bucket = StrictFirestore(require_begun=True), Bucket()
    monkeypatch.setattr(legal_holds, 'account_deletion_firestore_client', lambda **_kwargs: authority)
    monkeypatch.setattr(storage, '_get_storage_client', lambda: Client(bucket))
    monkeypatch.setattr(storage, 'uses_real_gcs_bucket', lambda _bucket: True)
    monkeypatch.setattr(storage, 'syncing_local_bucket', bucket.name)
    monkeypatch.setattr(storage, '_get_signed_url', lambda *_args: 'https://signed')
    for name in ('OMI_ENV_STAGE', 'PROVIDER_MODE', holds.SYNCING_LOCAL_BUCKET_ENV, holds.STAGING_BUCKET_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(holds, '_firestore_client', lambda: authority)
    monkeypatch.setattr(holds, '_storage_client', lambda: Client(bucket))
    monkeypatch.setattr(holds, 'STAGING_PATCH_WORKERS', 1)
    deferred = {'without_armed_erasure': 0, 'capped': False}
    state = lambda client, uid: {'hold': legal_holds.read_legal_hold(uid), 'held_deferred_deletes': deferred}
    monkeypatch.setattr(holds, '_state', state)
    bucket.authority = authority
    bucket.later = MagicMock()
    monkeypatch.setattr(storage._syncing_temporal_deleter, 'schedule', bucket.later)
    return bucket


def operator(command):
    ctx = support_actions.ActionContext(ticket='t-1', actor='operator', reason='test', agent='test', apply=True)
    record = MagicMock(summary={})
    return command(argparse.Namespace(uid='owner', review_by=None), ctx, record)


def upload(name):
    if name == ARCHIVE:
        assert storage.upload_import_archive('owner', 'job', '/dev/null') == (holds.DEFAULT_SYNCING_LOCAL_BUCKET, name)
        return None
    url, receipt = storage.get_syncing_file_temporal_signed_url_with_receipt(name, 'owner')
    assert url == 'https://signed'
    return receipt


def erase(name, receipt):
    """What the app does: 8 minutes after a chat input, or when an import ends."""
    if name == ARCHIVE:
        return storage.delete_import_archive(holds.DEFAULT_SYNCING_LOCAL_BUCKET, name)
    return storage.delete_syncing_temporal_file(receipt)


def counted(reason):
    return TEMPORARY_FILES.labels(reason=reason)._value.get()


@pytest.fixture(params=[CHAT, ARCHIVE])
def name(request):
    return request.param


def test_a_file_without_a_hold_is_erased_by_the_app(world, name):
    receipt = upload(name)
    (version,) = world.stored(name)
    assert not version.temporary_hold and version.metadata == {}
    erase(name, receipt)
    assert world.stored(name) == []  # Erased, not hidden.
    world.later.assert_not_called()


def test_a_held_file_outlives_the_app_and_the_bucket_rule_until_release(world, name):
    operator(holds.place)
    before = counted('hold')
    receipt = upload(name)
    erase(name, receipt)
    world.rule(days=30)
    (version,) = world.stored(name)
    assert version.temporary_hold and version.time_deleted is None and counted('hold') == before + 1
    operator(holds.release)
    assert not version.temporary_hold and version.metadata == {}
    world.rule(days=3)
    assert world.stored(name) == []


@pytest.mark.parametrize('moment', ['during the upload', 'before the check protects', 'between upload and erase'])
def test_a_hold_placed_at_any_moment_keeps_the_file(world, name, moment):
    def place_once():
        world.on_upload = world.on_patch = lambda: None
        operator(holds.place)

    if moment == 'during the upload':
        world.on_upload = place_once
    if moment == 'before the check protects':
        # Both the upload and a rerun of `hold place` protect the same file.
        legal_holds.place_legal_hold('owner', issuer='admin')
        world.on_patch = place_once
    receipt = upload(name)
    if moment == 'between upload and erase':
        operator(holds.place)
    erase(name, receipt)
    world.rule(days=30)
    (version,) = world.stored(name)
    assert version.temporary_hold and version.time_deleted is None


def test_a_hold_placed_while_the_erase_starts_keeps_the_file(world, name, monkeypatch):
    receipt = upload(name)
    gate = legal_holds.background_erase_gate

    def late(uid):
        operator(holds.place)
        return gate(uid)

    monkeypatch.setattr(legal_holds, 'background_erase_gate', late)
    erase(name, receipt)
    (version,) = world.stored(name)
    assert version.temporary_hold


def once(world, command):
    """Run ``command`` as another process, just before the next change to a file reaches storage."""

    def run():
        world.on_patch = lambda: None
        Context().run(command)

    world.on_patch = run


@pytest.mark.parametrize('by', ['upload', 'erase'])
def test_a_release_that_ran_before_the_mark_landed_does_not_keep_the_file_for_good(world, name, by):
    if by == 'erase':
        receipt = upload(name)
        legal_holds.place_legal_hold('owner', issuer='admin')
        once(world, lambda: operator(holds.release))
        erase(name, receipt)
        assert world.stored(name) == []
        return
    operator(holds.place)
    once(world, lambda: operator(holds.release))
    upload(name)  # The process stops here, so no erase follows.
    world.rule(days=3)
    assert world.stored(name) == []


def test_an_operators_own_hold_outlives_ours(world, name):
    receipt = upload(name)
    world.stored(name)[0].temporary_hold = True
    operator(holds.place)
    legal_holds.place_legal_hold('owner', issuer='admin', active=False)  # The release has not reached the file yet.
    erase(name, receipt)
    world.rule(days=30)
    (version,) = world.stored(name)
    assert version.temporary_hold and version.metadata == {}


def test_a_new_hold_cannot_lose_the_mark_that_the_erase_takes_off(world, name):
    operator(holds.place)
    receipt = upload(name)
    legal_holds.place_legal_hold('owner', issuer='admin', active=False)
    refused = []

    def place_again():
        with pytest.raises(legal_holds.DestructiveOperationInProgress):
            operator(holds.place)
        refused.append(True)

    once(world, place_again)
    erase(name, receipt)
    assert refused and world.stored(name) == []  # The operator is told to rerun, so no hold relies on this file.


def test_a_hold_placed_right_before_the_erase_takes_a_mark_off_keeps_it(world, name, monkeypatch):
    operator(holds.place)
    receipt = upload(name)
    legal_holds.place_legal_hold('owner', issuer='admin', active=False)
    gate = legal_holds.background_erase_gate

    def late(uid):
        operator(holds.place)
        return gate(uid)

    monkeypatch.setattr(legal_holds, 'background_erase_gate', late)
    erase(name, receipt)
    world.rule(days=30)
    (version,) = world.stored(name)
    assert version.temporary_hold and version.time_deleted is None


@pytest.mark.parametrize('step', ['_unmark', 'carries_legal_hold'])
def test_a_hold_placed_after_the_gate_ran_out_keeps_the_file(world, name, monkeypatch, step):
    """The gate covers 20 seconds and one erase sends two requests: each is allowed on its own."""
    operator(holds.place)
    receipt, real = upload(name), getattr(temporary_files, step)
    legal_holds.place_legal_hold('owner', issuer='admin', active=False)  # The release has not reached the file yet.

    def slow(*args):
        done, token = real(*args), legal_holds._BACKGROUND_ERASE.get().token
        legal_holds._release_background_erase_transaction(
            world.authority.transaction(), world.authority, 'owner', token
        )
        legal_holds.place_legal_hold('owner', issuer='admin')
        return done

    monkeypatch.setattr(temporary_files, step, slow)
    before = counted('hold')
    erase(name, receipt)
    (version,) = world.stored(name)
    assert version.temporary_hold == (step == 'carries_legal_hold') and counted('hold') == before + 1


def test_a_change_between_reading_and_erasing_is_retried(world, name, monkeypatch):
    receipt = upload(name)
    monkeypatch.setattr(Blob, 'delete', MagicMock(side_effect=PreconditionFailed('metageneration')))
    before = counted('busy')
    erase(name, receipt)
    assert counted('busy') == before + 1 and len(world.stored(name)) == 1
    world.later.assert_called_once()


def test_a_missing_permission_is_not_counted_as_a_hold(world, name, monkeypatch):
    receipt = upload(name)
    denied = PermissionDenied('no access', errors=[object()])  # Firestore puts the gRPC call here, not a dict.
    monkeypatch.setattr(legal_holds, 'read_legal_hold', MagicMock(side_effect=denied))
    before = counted('hold'), counted('other')
    erase(name, receipt)
    assert (counted('hold'), counted('other')) == (before[0], before[1] + 1)
    world.later.assert_called_once()


def test_the_same_client_file_name_can_be_sent_twice_under_a_hold(world):
    operator(holds.place)
    receipts = [upload('syncing/owner/audio_1.wav') for _ in range(2)]
    assert len({receipt.file_path for receipt in receipts}) == 2
    assert all(world.live(receipt.file_path).temporary_hold for receipt in receipts)
    assert all(storage._owner_uid_from_sync_path(receipt.file_path) == 'owner' for receipt in receipts)


def test_an_unreadable_hold_fails_neither_the_upload_nor_the_file(world, name, monkeypatch):
    read = legal_holds.read_legal_hold
    monkeypatch.setattr(legal_holds, 'read_legal_hold', MagicMock(side_effect=ServiceUnavailable('down')))
    before = counted('unverified')
    receipt = upload(name)
    assert counted('unverified') == before + 1
    erase(name, receipt)
    world.rule(days=6)
    (version,) = world.stored(name)
    assert version.time_deleted is None  # Kept, and not hidden.
    retry, delay = world.later.call_args.args
    assert delay == storage.SYNCING_TEMPORAL_DELETE_DELAY_SECONDS == 480

    monkeypatch.setattr(legal_holds, 'read_legal_hold', read)
    storage.delete_syncing_temporal_file(retry)
    assert world.stored(name) == []


@pytest.mark.parametrize('held', [False, True])
def test_after_the_last_failed_retry_only_a_file_without_a_hold_goes(world, name, held, monkeypatch):
    if held:
        operator(holds.place)
    retries = storage.SyncingTemporalFileReceipt.retries_left
    with monkeypatch.context() as outage:
        outage.setattr(legal_holds, 'read_legal_hold', MagicMock(side_effect=ServiceUnavailable('down')))
        erase(name, upload(name))
        for _ in range(retries):
            storage.delete_syncing_temporal_file(world.later.call_args.args[0])
    assert world.later.call_count == retries  # The fifth retry schedules nothing more.
    (version,) = world.stored(name)
    world.rule(days=6)
    assert version.time_deleted is None
    if held:
        operator(holds.place)  # What the 6-hourly job does for every active hold.
    world.rule(days=30)
    assert world.stored(name) == ([version] if held else [])


def test_a_busy_gate_is_retried(world, name):
    receipt = upload(name)
    legal_holds._hold_background_erase_gate('owner', 'go', world.authority, renew=False)
    before = counted('busy')
    erase(name, receipt)
    assert len(world.stored(name)) == 1 and counted('busy') == before + 1
    world.later.assert_called_once()


def test_a_refused_protection_is_counted_and_the_erase_protects_instead(world, name):
    operator(holds.place)
    world.refuse_patch = ServiceUnavailable('down')
    before = counted('unprotected')
    receipt = upload(name)
    assert counted('unprotected') == before + 1 and not world.stored(name)[0].temporary_hold
    world.refuse_patch = None
    erase(name, receipt)
    assert world.stored(name)[0].temporary_hold


@pytest.mark.parametrize('seen_first', [True, False])
def test_a_storage_refusal_for_another_hold_stays_quiet(world, name, seen_first, monkeypatch):
    receipt = upload(name)
    before = counted('hold')
    if seen_first:
        world.stored(name)[0].temporary_hold = True  # An operator's own hold, with no marker of ours.
    else:
        monkeypatch.setattr(Blob, 'delete', MagicMock(side_effect=HELD))
    erase(name, receipt)
    assert len(world.stored(name)) == 1 and counted('hold') == before + 1
    world.later.assert_not_called()


def test_place_and_release_reach_a_hidden_version(world, name):
    upload(name)
    (version,) = world.stored(name)
    version.time_deleted = datetime.now(timezone.utc)
    legacy = world.files.setdefault('syncing/owner/old.wav', [Version(1, None)])[0]
    legacy.time_deleted = version.time_deleted
    assert operator(holds.place)['syncing_local']['held'] == 1  # No rule erases the one without a Custom-Time.
    world.rule(days=5)
    assert world.stored(name) == [version] and version.temporary_hold
    assert operator(holds.release)['syncing_local']['released'] == 1 and not version.temporary_hold


def test_a_receipt_without_an_owner_or_a_generation_keeps_the_file(world):
    upload(CHAT)
    for reason, owner, generation in (('no_owner', '', 1), ('no_generation', 'owner', None)):
        before = counted(reason)
        storage.delete_syncing_temporal_file(storage.SyncingTemporalFileReceipt(CHAT, owner, 'sync', generation))
        assert counted(reason) == before + 1
    assert len(world.stored(CHAT)) == 1


def test_a_newer_upload_of_the_same_name_is_not_erased(world):
    receipt = upload(CHAT)
    upload(CHAT)
    erase(CHAT, receipt)
    assert world.live(CHAT).generation == 2
