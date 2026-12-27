"""The rule for shared originals asks real queries: which upload still waits with a file, and where a merge by hand went.

Owns the query of ``archive_links.waits_for``. What an answer means is tested in tests/unit/test_sound_erasure_rule.py.
"""

import json
import os
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore

from database import archive_links, sound_erasure_rule as rule

pytestmark = pytest.mark.integration

PATH = 'raw-mobile-batch/u/audio.bin/abc.bin'
MARK = {'deleted_at': datetime(2026, 12, 26, tzinfo=timezone.utc), 'erases_voice_samples': True}


@pytest.fixture
def client(monkeypatch):
    host = os.environ.get('FIRESTORE_EMULATOR_HOST', '')
    if not host.startswith(('127.0.0.1:', 'localhost:')):
        pytest.skip('loopback Firestore emulator required; no cloud fallback')
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setenv('SYNC_ARCHIVE_FOLLOWUP_ENABLED', 'true')
    return firestore.Client(project=f'demo-sound-rule-{uuid4().hex[:12]}', credentials=AnonymousCredentials())


def ask(client, *links):
    file = SimpleNamespace(
        name=PATH,
        metadata={'final_conversation_ids': json.dumps(links)},
        generation=17,
        metageneration=3,
        temporary_hold=None,
        event_based_hold=None,
        retention_expiration_time=None,
        reload=lambda **_: None,
    )
    return rule.original(client, 'u', file)[:2]


def test_an_upload_that_waits_keeps_its_files(client):
    user = client.collection('users').document('u')
    user.collection('deleted_conversations').document('a').set(MARK)
    assert ask(client, 'a') == (rule.MAY_GO, 'all_deleted')

    archive_links.register('u', 'another upload', 'raw-mobile-batch/u/other.bin/abc.bin', None, firestore_client=client)
    assert ask(client, 'a') == (rule.MAY_GO, 'all_deleted')
    archive_links.register('u', 'upload', 'raw-mobile-batch/u/other.bin/abc.bin', None, firestore_client=client)
    archive_links.register('u', 'upload', PATH, None, firestore_client=client)
    assert ask(client, 'a') == (rule.MUST_STAY, 'upload_unfinished')


def test_a_merge_by_hand_leads_to_what_it_became(client):
    user = client.collection('users').document('u')
    job = {'uid': 'u', 'kind': 'conversation_merge', 'phase': 'source_cleanup', 'status': 'completed'}
    jobs = client.collection('conversation_finalization_jobs')
    jobs.document('job').set({**job, 'conversation_ids': ['a', 'b'], 'merge_target_id': 'm'})
    assert ask(client, 'a', 'b') == (rule.UNKNOWN, 'no_mark')
    user.collection('conversations').document('m').set({'status': 'completed'})
    assert ask(client, 'a', 'b') == (rule.MUST_STAY, 'conversation_lives')
    user.collection('conversations').document('m').delete()
    user.collection('deleted_conversations').document('m').set(MARK)
    assert ask(client, 'a', 'b') == (rule.MAY_GO, 'all_deleted')
