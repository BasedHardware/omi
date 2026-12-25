"""The owner is recognised on a card Go Batch built, from the card and workerd's answer alone.

``go_unit_evidence.json`` holds both. Go's own tests write them: batchconv/evidence_fixture_test.go builds the
lines and workerd/session_evidence_test.go the answer.
"""

import base64
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
from types import SimpleNamespace
import wave

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from google.api_core.exceptions import NotFound
import numpy as np
import pytest

from config.policy import ProjectionPolicy
from database import batch_pipeline_reads
from database.batch_pipeline_privacy import PRIVACY_COLLECTION
from database.batch_pipeline_store import FirestoreStore
from models.conversation import Conversation
from models.structured import Structured
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils.batch_pipeline import go_session, go_units
from utils.batch_pipeline.contracts import Priority, ProjectionBinding
from utils.batch_pipeline.go_transport import GoAdmissionUnavailable
from utils.batch_pipeline.session_objects import _prefix
from utils.conversations import batch_identity_evidence, final_pass_batch as batch, speaker_resolution as stage
from utils.encryption import derive_key

FIXTURE = json.loads((Path(__file__).parents[1] / 'fixtures' / 'go_unit_evidence.json').read_text())
UID, RECORDING, KEYS = FIXTURE['uid'], FIXTURE['recording'], [piece['key'] for piece in FIXTURE['pieces']]
PRIVACY_KEY = hashlib.sha256(UID.encode()).hexdigest()
OWNER, OTHER = 1000, 2000  # The PCM level that stands for each voice.


def staged(piece):
    """The piece's audio as Go stages it: WAV, sealed for its owner and bound to its key."""
    pcm = np.full(int((piece['end'] - piece['start']) * 16000), OWNER, dtype=np.int16)
    for turn in piece['result']['diarization']['turns']:
        if turn['speaker'] != 'SPEAKER_00':
            pcm[int(turn['start'] * 16000) : int(turn['end'] * 16000)] = OTHER
    output = io.BytesIO()
    with wave.open(output, 'wb') as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(pcm.tobytes())
    body = f'audio:{piece["key"]}:'.encode() + output.getvalue()
    return base64.b64encode(b'n' * 12 + AESGCM(derive_key(UID)).encrypt(b'n' * 12, body, None))


class World:
    """One published Go recording: its Firestore rows, its staged audio and the workerd that knows it."""

    bucket_name, namespace = 'staging', 'batch_pipeline_dev'

    def __init__(self):
        self.reply, self.calls, self.embedded = deepcopy(FIXTURE['reply']), [], 0
        self.down, self.during = False, lambda: None
        self.objects = {}
        self.client = StrictFirestore(
            {
                ('users', UID): {'data_protection_level': 'standard'},
                (PRIVACY_COLLECTION, PRIVACY_KEY): {'generation': 4},
                ('users', UID, 'conversations', RECORDING): {'id': RECORDING},
            }
        )
        self.store = FirestoreStore('batch_pipeline_dev', firestore_client=self.client)
        self.conversation = Conversation(
            id=RECORDING,
            created_at=datetime.fromtimestamp(FIXTURE['origin'], timezone.utc),
            started_at=datetime.fromtimestamp(FIXTURE['origin'], timezone.utc),
            finished_at=datetime.fromtimestamp(FIXTURE['pieces'][-1]['end'], timezone.utc),
            structured=Structured(),
            transcript_segments=deepcopy(FIXTURE['segments']),
            private_cloud_sync_enabled=True,
        )

    # workerd
    def call(self, method, path, uid, body=None, **_):
        assert (method, path, uid) == ('POST', go_session.EVIDENCE_PATH, UID)
        asked = json.loads(body)
        self.calls.append(asked)
        if self.down:
            raise GoAdmissionUnavailable('down')
        pieces = [dict(piece) for piece in self.reply.get('pieces', ()) if piece['key'] in asked['keys']]
        if not asked.get('results'):
            for piece in pieces:
                piece.pop('result', None)
        return {**self.reply, 'pieces': pieces}

    # The staging bucket
    @property
    def bucket(self):
        return self

    def blob(self, name, generation):
        def download_as_bytes(**_):
            if (name, generation) not in self.objects:
                raise NotFound(name)
            return self.objects[name, generation]

        return SimpleNamespace(download_as_bytes=download_as_bytes)

    # The speaker model
    def embed(self, clip, *_, **__):
        self.embedded += 1
        with wave.open(io.BytesIO(clip)) as wav:
            voice = np.median(np.frombuffer(wav.readframes(wav.getnframes()), dtype=np.int16))
        self.during()
        return np.eye(1, 256, 0 if voice == OWNER else 1)[0]

    def resolve(self):
        stage.resolve_speakers_for_processing(UID, self.conversation)
        return [segment.text for segment in self.conversation.transcript_segments if segment.is_user]


@pytest.fixture
def world(monkeypatch):
    for name, value in {
        'OMI_ENV_STAGE': 'dev',
        'BATCH_CONVERSATION_SPEAKERS_ENABLED': 'true',
        'BATCH_ORIGINAL_IDENTITY_EVIDENCE_ENABLED': 'true',
        'BATCH_FINAL_PASS_ENABLED': 'false',
        'CONVERSATION_SPEAKER_RESOLUTION_ENABLED': 'true',
    }.items():
        monkeypatch.setenv(name, value)
    world = World()
    for piece, answer in zip(FIXTURE['pieces'], world.reply['pieces']):
        item = SimpleNamespace(owner_id=UID, segment_id=piece['key'])
        name = _prefix(world, item) + 'audio'
        generation = int(answer['audio_uri'].partition('#')[2])
        answer['audio_uri'] = f'gs://{world.bucket_name}/{name}#{generation}'
        world.objects[name, generation] = staged(piece)
    monkeypatch.setattr(go_session, '_call', world.call)
    monkeypatch.setattr(batch, 'FirestoreStore', lambda *_: world.store)
    monkeypatch.setattr(batch, 'artifacts_for', lambda _: world)
    monkeypatch.setattr(batch, 'current_stage', lambda: 'dev')
    # StrictFirestore models transaction ordering, not the transport's deadlines.
    monkeypatch.setattr(batch_pipeline_reads, 'read_snapshot', lambda store, body, budget: store.run(body))
    monkeypatch.setattr(stage.conversations_db, 'get_manual_speaker_receipt', lambda *_: {})
    monkeypatch.setattr(stage.speaker_evidence, 'begin', lambda *_: None)
    monkeypatch.setattr(stage.speaker_evidence, 'finish', lambda *_: None)
    monkeypatch.setattr(stage, 'speaker_embedding_configured', lambda: True)
    monkeypatch.setattr(stage, 'load_voiceprints_for_resolution', lambda *_, **__: {'user': np.eye(1, 256)[0]})
    monkeypatch.setattr(stage, 'download_speaker_embedding_cache', lambda *_: None)
    monkeypatch.setattr(stage, 'upload_speaker_embedding_cache', lambda *_: None)
    monkeypatch.setattr(stage, 'extract_embedding_from_bytes', world.embed)
    return world


def test_owner_is_recognised_on_a_card_go_built(world):
    before = [(s.id, s.text, s.start, s.end) for s in world.conversation.transcript_segments]
    assert world.resolve() == ['I will send the report on friday.', 'Remind me to call Ana tomorrow.']
    assert world.conversation.speaker_resolution.status == 'resolved'
    assert [(s.id, s.text, s.start, s.end) for s in world.conversation.transcript_segments] == before


@pytest.mark.parametrize('seconds, inline', [(60, 1), (0, 2)])
def test_a_privacy_check_asks_about_the_whole_card_at_once(world, monkeypatch, seconds, inline):
    monkeypatch.setattr(go_units, 'INLINE_SECONDS', seconds)
    world.resolve()
    # The lookup, one page of words, the checks before a piece's audio reaches the model, then always a new one
    # before and after the voice cache is saved.
    assert [sorted(call['keys']) for call in world.calls] == [KEYS] * (4 + inline)
    assert [bool(call.get('results')) for call in world.calls] == [False, True] + [False] * (2 + inline)


def _state(state):
    def change(world):
        piece = world.reply['pieces'][0]
        world.reply['pieces'][0] = {'key': piece['key'], 'state': state}

    return change


def _other_card(world):
    world.reply['pieces'][0]['conversation_id'] = 'another-card'


def _account(**fields):
    return lambda world: world.client.rows[('users', UID)].update(fields)


def _generation_moved(world):
    world.client.rows[(PRIVACY_COLLECTION, PRIVACY_KEY)]['generation'] = 5


def _conversation_deleted(world):
    world.client.rows[('users', UID, 'deleted_conversations', RECORDING)] = {}


def _erased(world):
    world.reply = {'version': 1, 'gone': True}


def _down(world):
    world.down = True


REFUSALS = {
    'deleted or revoked in workerd': _state('refused'),
    'audio expired': _state('expired'),
    'lines moved to another card': _other_card,
    'account erased': _erased,
    'cloud sync turned off': _account(private_cloud_sync_enabled=False),
    'conversation deleted': _conversation_deleted,
    'privacy generation moved on': _generation_moved,
}


@pytest.mark.parametrize('change', [*REFUSALS.values(), _down], ids=[*REFUSALS, 'workerd down'])
def test_nothing_is_heard_without_every_piece_still_allowed(world, change):
    change(world)
    assert world.resolve() == []
    assert world.embedded == 0


@pytest.mark.parametrize('change', [*REFUSALS.values(), _down], ids=[*REFUSALS, 'workerd down'])
def test_a_change_while_the_model_runs_publishes_no_name(world, change):
    world.during = lambda: change(world)
    assert world.resolve() == []
    assert world.embedded


def test_deleted_audio_names_no_one(world):
    world.objects.clear()
    assert world.resolve() == []
    assert world.embedded == 0


def test_changed_words_are_not_matched_to_the_old_card(world):
    world.during = lambda: world.reply['pieces'][1].update(result_sha256='0' * 64)
    assert world.resolve() == []


def test_a_unit_python_transcribed_never_asks_workerd(world, monkeypatch):
    monkeypatch.setattr(batch, 'load_reference', lambda *_, **__: (_ for _ in ()).throw(RuntimeError('read failed')))
    assert world.resolve() == []
    assert not world.calls


def test_a_card_joined_with_one_recorded_with_sync_off_is_not_listened_to(world, monkeypatch):
    """The joined card itself says "on". The unit recorded with sync off still stops the whole step."""
    first = world.conversation.transcript_segments[0]
    unit = 'python-sync-off'
    world.conversation.transcript_segments.append(
        first.model_copy(
            update={
                'id': 'off-line',
                'speaker_id_scope': f'final:batch:{unit}',
                'provider_speaker': {**(first.provider_speaker or {}), 'scope': f'final:batch:{unit}'},
            }
        )
    )
    item = go_units.GoUnit(
        segment_id=unit,
        owner_id=UID,
        capture_at=0,
        audio_uri='gs://staging/off#1',
        duration_seconds=1,
        priority=Priority.FRESH,
    )
    binding = ProjectionBinding(owner_id=UID, job_id='job', content_id=unit, segment_ids=(unit,))
    off = (item, 'result', binding, ProjectionPolicy())
    read = batch.load_reference
    monkeypatch.setattr(
        batch, 'load_reference', lambda _s, _u, name, *a, **kw: off if name == unit else read(_s, _u, name, *a, **kw)
    )
    stops = []
    monkeypatch.setattr(batch_identity_evidence, 'resolver_counts', lambda **counts: stops.append(counts))
    assert world.resolve() == []
    assert world.embedded == 0
    assert 'private_cloud_disabled' in [counts.get('stop_reason') for counts in stops]


def test_lookups_are_counted_by_answer(world):
    def counts():
        return {name: go_units.LOOKUPS.labels(name)._value.get() for name in ('ready', 'absent', 'expired')}

    before = counts()
    _state('expired')(world)
    world.reply['pieces'].pop()
    world.resolve()
    assert {name: value - before[name] for name, value in counts().items()} == {'ready': 0, 'absent': 1, 'expired': 1}
