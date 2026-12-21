"""Exercise the Python producer on the same emulator documents as listend."""

import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

assert os.environ['FIRESTORE_EMULATOR_HOST'].split(':')[0] in ('localhost', '127.0.0.1')
sys.path.insert(0, str(Path(__file__).resolve().parents[5] / 'backend'))
os.environ.update(
    LISTEN_BATCH_RECONNECT_ENABLED='true',
    LISTEN_BATCH_RECONNECT_GRACE_SECONDS='60',
    HOSTED_PUSHER_API_URL='http://localhost',
    AUDIO_DURABLE_OUTBOX_ENABLED='true',
    LISTEN_LIFECYCLE_EPOCH='off',
)
from google.cloud import firestore
from config import server_batch
from database import listen_batch_reconnect as producer
from database.server_batch_audio import note_server_batch_audio

project, owner, *fresh = sys.argv[1:]
if fresh:
    os.environ.update(SERVER_BATCH_ONLY_ENABLED='true', SERVER_BATCH_ONLY_MOBILE_PERCENT='100')
    conversation = recording = origin = fresh[0]
    device = 'ios_abcdef01'
else:
    conversation, recording, origin, device = 'c', 'r', 'origin', 'device'
assert project.startswith('demo-')
client = firestore.Client(project=project)
now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
ref = client.document(f'users/{owner}/conversations/{conversation}')
row = ref.get().to_dict()
host = SimpleNamespace(
    request=SimpleNamespace(uid=owner, language='en', source='omi', onboarding_mode=False),
    language='en',
    language_profile=SimpleNamespace(primary='en', expected=('en',)),
    client_device_context=SimpleNamespace(platform='ios'),
    private_cloud_sync_enabled=True,
    use_custom_stt=False,
    is_multi_channel=False,
    pusher_enabled=True,
    batch_record_capture=row,
)
if fresh:
    assert server_batch.eligible(row, owner, batch_admitted=True)
    assert server_batch.owned(row) and server_batch.has_retained_audio(row)
    binding = client.document(f'users/{owner}/recording_sessions/{recording}').get().to_dict()
    assert binding['conversation_id'] == conversation and binding['lifecycle_sequence'] == 0
    assert binding['listen_producer_token'] == row['listen_batch_producer']['token']
assert server_batch.suppress_live(host)
for field in ('private_cloud_sync_enabled', 'use_custom_stt', 'is_multi_channel', 'pusher_enabled'):
    original = getattr(host, field)
    setattr(host, field, not original)
    assert not server_batch.suppress_live(host), field
    setattr(host, field, original)
assert not server_batch.suppress_live(SimpleNamespace(**{**vars(host), 'batch_record_capture': {}}))
before = row['listen_batch_producer']
assert before['phase'] == 'disconnected' and before['drained']
assert before['deadline_at'] == now + timedelta(seconds=60)
args = dict(origin_id=origin, source='omi', device_id=device, now=now, timeout=120, firestore_client=client)
assert producer.claim(owner, conversation, recording, token='python', **args) == 'claimed'
active = ref.get().to_dict()['listen_batch_producer']
assert active == {
    **{k: v for k, v in before.items() if k != 'deadline_at'},
    'phase': 'active', 'drained': False, 'token': 'python',
}
assert producer.claim(owner, conversation, recording, token='other', **args) == 'busy'
if fresh:
    start = now.timestamp()
    now += timedelta(seconds=130)
    assert note_server_batch_audio(
        owner, conversation, start, now.timestamp(), producer_token='python', firestore_client=client
    )
    assert ref.get().to_dict()['recorded_end'] == now
    before['deadline_at'] = now + timedelta(seconds=60)
assert producer.disconnect(
    owner, conversation, recording, 'python', disconnected_at=now, now=now, timeout=120, firestore_client=client
) == 'held'
assert ref.get().to_dict()['listen_batch_producer'] == {**before, 'token': 'python'}
