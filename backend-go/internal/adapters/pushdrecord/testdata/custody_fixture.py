"""Bidirectional mixed-engine Firestore contract on the local emulator."""

import os
from pathlib import Path
import sys

assert sys.version_info[:2] == (3, 11)
assert os.environ.get('FIRESTORE_EMULATOR_HOST')
os.environ['RECORD_TOKEN_LEASE_MODE'] = 'off'
os.environ['PIPELINE_LEDGER'] = 'off'
sys.path.insert(0, str(Path(__file__).resolve().parents[5] / 'backend'))

from google.cloud import firestore
from database.record_audio import seal_record_audio, set_record_upload_pending
from database.record_pushd_inventory import inventory_count, marked_paths, reconcile_stale_marker

project, phase = sys.argv[1:]
assert project.startswith('demo-')
client = firestore.Client(project=project)
ref = client.document('users/owner/conversations/capture')
if phase == 'begin':
    ref.set({'record_lane_owner': 'batch_sync_v1'})
    assert set_record_upload_pending(
        'owner', 'capture', 'py-token', True,
        producer={'pod': 'pusher-test', 'process_started_at': 9900},
        firestore_client=client,
    )
elif phase == 'clear':
    assert inventory_count(client) == 1
    assert marked_paths(client) == [ref.path]
    assert ref.get().to_dict()['record_upload_sessions']['go-token'] == {
        'pod': 'pushd-test', 'producer_engine': 'pushd', 'process_started_at': 9900.0,
    }
    assert set_record_upload_pending('owner', 'capture', 'py-token', False, firestore_client=client)
    reconcile_stale_marker(client, ref.path)
    assert ref.get().to_dict()['record_pushd_tokens_held'] is True
    assert seal_record_audio('owner', 'capture', firestore_client=client) == 'producer_pending'
elif phase == 'seal':
    assert inventory_count(client) == 0
    assert 'record_pushd_tokens_held' not in ref.get().to_dict()
    assert seal_record_audio('owner', 'capture', firestore_client=client) is None
    assert ref.get().to_dict()['record_audio_closed'] is True
    ref.update({'record_pushd_tokens_held': True})
    assert inventory_count(client) == 1
    reconcile_stale_marker(client, ref.path)
    assert inventory_count(client) == 0
    ref.update({'record_pushd_tokens_held': True})
    ref.delete()
    assert inventory_count(client) == 0
else:
    raise AssertionError(phase)
