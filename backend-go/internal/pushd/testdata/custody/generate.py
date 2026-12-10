# Regenerates golden.json from the real Python custody functions. Run from backend/:
#   OMI_ENV_STAGE=local .venv/bin/python -I ../backend-go/internal/pushd/testdata/custody/generate.py \
#     > ../backend-go/internal/pushd/testdata/custody/golden.json
# It calls audio_custody_ack_frame, commit_pcm_window (with commit_capture stubbed to capture
# its arguments), append_window_run, provenance and encrypt_audio_chunk with a fixed nonce.
import os, sys, json, hashlib
os.environ.setdefault('ENCRYPTION_SECRET', 'omi-test-secret-0123456789abcdefghijklmnop')
os.environ['AUDIO_CUSTODY_PCM_COMPRESSION_ENABLED'] = 'false'
sys.path.insert(0, os.getcwd())
out = {}
from utils.pusher_protocol import audio_custody_ack_frame
receipt = dict(bucket='private-bucket', path='raw-live/uid-1/conv-1/481611/0/root/7/abc.bin.enc', generation='1733800000123456',
               sha256='a'*64, manifest_path='audio-outbox/uid-1/conv-1/481611/0/root/7/bcd.bin.enc', manifest_generation='1733800000123999',
               manifest_sha256='b'*64, pcm_sha256='c'*64, conversation_id='conv-é\U0001F600', start=1733800000.5, samples=16000, sample_rate=16000)
out['ack'] = audio_custody_ack_frame(receipt).hex()
r2 = dict(receipt, pcm_sha256=None, conversation_id=None, start=1733800000.0)
out['ack_none'] = audio_custody_ack_frame(r2).hex()
vals = [0.0, -0.0, 1.0, 0.5, 1733800000.5, 1733800000.0, 1e16, 1e15, 1234567890123456.0, 12345678901234567.0, 0.0001, 0.00001, 1.5e-7, -2.25, 123.456, 1/3, 2**53+0.0, 1e300, 5e-324]
out['floats'] = [[x.hex(), repr(x)] for x in vals]
out['floordiv'] = [[x.hex(), str(int(x // 3600))] for x in [1733800000.5, 3600.0, 3599.999999999, 7200.0 - 1e-9, 0.0, 1e12+0.25]]
from utils.other import audio_outbox
captured = {}
def fake_commit_capture(uid, raw, name, metadata, frames, *, data_protection_level=None):
    captured.update(uid=uid, raw=raw, name=name, metadata=dict(metadata), frames=frames)
    return None
audio_outbox.commit_capture = fake_commit_capture
from utils.pusher_audio_window import append_window_run
from utils.pusher_protocol import ByteBudget
pcm1 = bytes(range(256)) * 2
pcm2 = bytes([7, 1]) * 300
buf = bytearray(); budget = ByteBudget(1 << 20)
f1, _ = append_window_run(durable=True, sequence=7, buffer=buf, audio_data=pcm1, start=1733800000.5, budget=budget)
f2, _ = append_window_run(durable=True, sequence=8, buffer=buf, audio_data=pcm2, start=1733800000.516, budget=budget, gap_before=True)
frames = [f1, f2]
audio_outbox.commit_pcm_window('uid-1', bytes(buf), 'conv-1', 1733800000.5, 16000, 'feedfacecafe', 7, frames, clock_source='server_projected')
md = dict(captured['metadata']); md['custody_schema'] = 'audio_custody_v1'
out['name'] = captured['name']
out['capture'] = md
out['frames'] = frames
media_meta_supplied = {**md, 'encrypted': 'true'}
from utils.other.raw_audio import provenance
out['media_provenance'] = provenance(captured['raw'], media_meta_supplied)
manifest = {'schema': 'audio_custody_v1', 'media': {'bucket': 'private-bucket', 'path': 'raw-live/uid-1/x.bin.enc', 'generation': '42', 'sha256': hashlib.sha256(captured['raw']).hexdigest()}, 'capture': md, 'frames': frames, 'capture_end_checkpoint': frames[-1]}
payload = json.dumps(manifest, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
out['manifest'] = payload.decode()
out['manifest_provenance'] = provenance(payload, {'format': 'audio-custody-manifest-v1', 'custody_schema': 'audio_custody_v1', 'conversation_id': None, 'encrypted': 'false'})
# unlinked name
audio_outbox.commit_pcm_window('uid-1', pcm2, None, 7199.75, 8000, 'root2', 0, [f2], clock_source='arrival_estimate')
out['name_unlinked'] = captured['name']
out['capture_unlinked'] = captured['metadata']
from utils import encryption
import utils.encryption as enc
orig = enc.os.urandom
enc.os.urandom = lambda n: bytes(range(n))
out['audio_chunk'] = encryption.encrypt_audio_chunk(b'hello custody', 'uid-1').hex()
enc.os.urandom = orig
out['secret'] = os.environ['ENCRYPTION_SECRET']
print(json.dumps(out, indent=1, sort_keys=True))
