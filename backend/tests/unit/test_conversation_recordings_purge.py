"""The recordings purge is a required account-wipe step: it must finish, or fail so the wipe is retried.

An unconfigured bucket is a no-op only outside production. A production deployment must name it, because
a skipped purge would otherwise be reported as a completed one.
"""

from types import SimpleNamespace

import pytest

from config.deletion_buckets import DeletionBucketNotConfigured
from utils.other import storage as storage_mod


class _Bucket:
    name = 'recordings'

    def __init__(self, *versions, broken=False, sticky=False):
        self.versions, self.broken, self.sticky = list(versions), broken, sticky

    def list_blobs(self, prefix, versions=False):
        if self.broken:
            raise RuntimeError('gcs down')
        return [self._blob(v) for v in self.versions if v[0].startswith(prefix) and (versions or v[2])]

    def _blob(self, version):
        def delete(**_kwargs):
            if not self.sticky:
                self.versions.remove(version)

        return SimpleNamespace(name=version[0], generation=version[1], metageneration=1, bucket=self, delete=delete)


@pytest.fixture
def use(monkeypatch):
    monkeypatch.delenv('PROVIDER_MODE', raising=False)
    monkeypatch.delenv('OMI_DEPLOYMENT', raising=False)
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setenv('BUCKET_MEMORIES_RECORDINGS', 'recordings')
    monkeypatch.setattr(storage_mod, 'memories_recordings_bucket', None)

    def install(bucket):
        monkeypatch.setattr(storage_mod, '_get_storage_client', lambda: SimpleNamespace(bucket=lambda name: bucket))
        return bucket

    return install


@pytest.mark.parametrize('value', [None, '', '  '])
def test_production_refuses_an_unconfigured_bucket(use, monkeypatch, value):
    use(None)
    if value is None:
        monkeypatch.delenv('BUCKET_MEMORIES_RECORDINGS')
    else:
        monkeypatch.setenv('BUCKET_MEMORIES_RECORDINGS', value)
    with pytest.raises(DeletionBucketNotConfigured, match='BUCKET_MEMORIES_RECORDINGS'):
        storage_mod.delete_all_conversation_recordings('uid1')


@pytest.mark.parametrize('stage, deployment', [('dev', ''), ('', ''), ('prod', 'staging')])
def test_unconfigured_bucket_is_a_no_op_outside_production(use, monkeypatch, stage, deployment):
    use(None)
    monkeypatch.delenv('BUCKET_MEMORIES_RECORDINGS')
    monkeypatch.setenv('OMI_ENV_STAGE', stage)
    monkeypatch.setenv('OMI_DEPLOYMENT', deployment)
    assert storage_mod.delete_all_conversation_recordings('uid1') == 0


def test_purges_only_the_owner_prefix(use):
    bucket = use(_Bucket(('uid1/a.wav', 1, True), ('uid10/b.wav', 1, True)))
    assert storage_mod.delete_all_conversation_recordings('uid1') == 1
    assert [v[0] for v in bucket.versions] == ['uid10/b.wav']


def test_purges_noncurrent_generations_of_a_real_bucket(use, monkeypatch):
    monkeypatch.setattr(storage_mod, 'uses_real_gcs_bucket', lambda _bucket: True)
    bucket = use(_Bucket(('uid1/a.wav', 1, False), ('uid1/a.wav', 2, True)))
    assert storage_mod.delete_all_conversation_recordings('uid1') == 2
    assert bucket.versions == []


@pytest.mark.parametrize('failure', ['broken', 'sticky'])
def test_a_storage_failure_or_leftover_raises(use, failure):
    use(_Bucket(('uid1/a.wav', 1, True), **{failure: True}))
    with pytest.raises(RuntimeError):
        storage_mod.delete_all_conversation_recordings('uid1')
