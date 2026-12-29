"""Every Python path that looks for an owner's Go session audio uses the folders that Go names, in the same order."""

import json
from pathlib import Path
from unittest.mock import MagicMock

from database.batch_pipeline_privacy import privacy_owner_key
from services.users import account_deletion_recheck as recheck
from utils.batch_pipeline.retention import purge_go_staging_owner
from utils.support import dsar_export_audio, holds

# TestSessionFoldersMatchPython reads the same file.
SHARED = json.loads(
    (
        Path(__file__).resolve().parents[3] / 'backend-go/internal/adapters/batchobjects/testdata/session_folders.json'
    ).read_text()
)
UID, NAMESPACE, FOLDERS = SHARED['uid'], SHARED['namespace'], SHARED['owner_folders']


def test_erasure_sweeps_the_folders_go_names(monkeypatch):
    monkeypatch.setenv('BUCKET_BATCH_PIPELINE', 'synthetic-batch')
    client = MagicMock()
    client.bucket.return_value.list_blobs.return_value = []
    purge_go_staging_owner(UID, NAMESPACE, storage_client=client)
    listed = [call.kwargs['prefix'] for call in client.bucket.return_value.list_blobs.call_args_list]
    # An empty folder costs the list and the check after it.
    assert listed == [prefix for prefix in FOLDERS for _ in range(2)]


def test_later_check_export_and_hold_look_in_the_folders_go_names(monkeypatch):
    monkeypatch.setenv('BUCKET_BATCH_PIPELINE', 'synthetic-batch')
    monkeypatch.setenv('OMI_ENV_STAGE', NAMESPACE.removeprefix('batch_pipeline_'))
    prefixes = dict(recheck._storage_targets(UID, include_expiring=True))['synthetic-batch']
    artifacts = f'batch-pipeline/{NAMESPACE}/owners/{privacy_owner_key(UID)}/'
    assert list(prefixes) == [artifacts, *FOLDERS]
    assert dsar_export_audio._session_audio_prefixes(NAMESPACE, privacy_owner_key(UID)) == FOLDERS
    assert [prefix for prefix in holds._session_staging_prefixes(UID) if f'/{NAMESPACE}/' in prefix] == FOLDERS
