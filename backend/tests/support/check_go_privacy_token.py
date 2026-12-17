"""Check the Python memo fence against a Go write on the local Firestore emulator."""

from datetime import datetime
import os
import sys
from unittest.mock import patch

from google.cloud import firestore

from database.batch_pipeline_privacy import matches_live_privacy_version, privacy_owner_key
from database.batch_privacy_attempt import token_version


def main():
    project, owner, old_token, old_time = sys.argv[1:]
    assert project.startswith('demo-') and os.environ.get('FIRESTORE_EMULATOR_HOST')
    stamp = datetime.fromisoformat(old_time.replace('Z', '+00:00'))
    nanos = int(old_time.partition('.')[2].rstrip('Z').ljust(9, '0')) if '.' in old_time else 0
    old_version = (old_token, stamp.isoformat(), nanos)
    client = firestore.Client(project=project)
    new_snapshot = client.collection('batch_pipeline_privacy').document(privacy_owner_key(owner)).get()
    new_version = token_version(new_snapshot)
    assert new_version is not None
    with (
        patch('database.batch_pipeline_privacy.lever_enabled', return_value=True),
        patch('database.batch_pipeline_privacy.lever_percent', return_value=0),
        patch('database.batch_pipeline_privacy.ttl_disabled', return_value=False),
    ):
        assert matches_live_privacy_version(client, owner, 7, new_version)
        assert not matches_live_privacy_version(client, owner, 7, old_version)


if __name__ == '__main__':
    main()
