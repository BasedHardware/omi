"""What production's processes do, one step at a time. Every function here runs in its own forked process.

``world.World.step`` forks, sets the role's production environment and calls one of these. Only places and models are
invented: storage is files, Cloud Tasks is a folder, and the speech, voice and notes models answer from the code in
``recordings``. Everything between them is the production code.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from functools import partial
import json
import os
from pathlib import Path
import struct
import time
import urllib.request

import numpy as np

from testing.lifecycle_sim import production, recordings
from testing.lifecycle_sim.google_stub import TaskQueue

# The world installs its storage client, then imports this module and with it the whole backend.
from main import app  # noqa: E402

from database import conversations as conversations_db, record_audio  # noqa: E402
from database._client import get_firestore_client  # noqa: E402
from database.batch_pipeline_store import FirestoreStore  # noqa: E402
import diarizer.batch_pipeline as gpu_pipeline  # noqa: E402
from diarizer.batch_pipeline_models import StagedAudio  # noqa: E402
from diarizer.batch_pipeline_runtime import SynchronizedWorker  # noqa: E402
from prometheus_client import CollectorRegistry  # noqa: E402
import uvicorn  # noqa: E402
from config.batch_pipeline_providers import provider_config  # noqa: E402
from google.api_core.exceptions import AlreadyExists, ServiceUnavailable  # noqa: E402
from google.cloud.firestore_v1.services.firestore import FirestoreClient  # noqa: E402
import httpx  # noqa: E402
from models.structured import Structured  # noqa: E402
from models.transcript_segment import TranscriptSegment  # noqa: E402
import utils.cloud_tasks as cloud_tasks  # noqa: E402
from utils.batch_pipeline import go_session, live, serving  # noqa: E402
import utils.batch_pipeline.compute_client as compute_client  # noqa: E402
import utils.batch_pipeline.pump as pump_module  # noqa: E402
import utils.batch_pipeline.remote_scheduler as remote_scheduler  # noqa: E402
from utils.batch_pipeline.artifact_policy import create_artifact_store  # noqa: E402
from utils.batch_pipeline.contracts import PoolCapacity  # noqa: E402
from utils.batch_pipeline.scheduler import Scheduler  # noqa: E402
from utils.batch_pipeline.session_objects import fetch_session_audio  # noqa: E402
from utils.batch_pipeline.stage_timings import StageTimings  # noqa: E402
from utils.conversations import finalizer, lifecycle  # noqa: E402
from utils.conversations import process_conversation as processing  # noqa: E402
from utils.conversations.memory_extraction_telemetry import (  # noqa: E402
    PATH_CANONICAL,
    ConversationMemoryExtractionResult,
    source_for_conversation,
)
from utils.conversations.v3 import client_capability, service as v3_service  # noqa: E402
import utils.conversations.v3.models as v3_models  # noqa: E402
from utils.other import storage as omi_storage  # noqa: E402
from utils.other.local_storage import LocalBlob, create_storage_client  # noqa: E402
from utils.pusher_audio_projection import PusherAudioProjection  # noqa: E402
from utils.rollout import runtime_percent  # noqa: E402
import utils.stt.local_vad as local_vad  # noqa: E402

DEVICE = 'invented1'
ONE_CONVERSATION = json.dumps(
    {'conversations': [{'first_line': 1, 'title': 'Invented talk', 'line': 'Invented.', 'kind': 'conversation'}]}
)


class Effects:
    """Counts the writes this process makes, and breaks one of them.

    ``kill_before`` and ``kill_after`` end the process around the write, as a lost machine does. ``refused`` never
    makes it; ``lost`` makes it and loses the answer, as a store that times out does.
    """

    def __init__(self, fault: dict | None):
        self.fault, self.seen = fault, 0

    def around(self, real, error=ServiceUnavailable):
        def call(*args, **kwargs):
            self.seen += 1
            mode = self.fault['mode'] if self.fault and self.seen == self.fault['at'] else None
            if mode == 'kill_before':
                os._exit(137)
            if mode == 'refused':
                raise error('injected')
            result = real(*args, **kwargs)
            if mode == 'kill_after':
                os._exit(137)
            if mode == 'lost':
                raise error('injected')
            return result

        return call


class BenchTasks:
    """The Cloud Tasks client, creating files."""

    def __init__(self, queue: TaskQueue):
        self.queue = queue

    @staticmethod
    def queue_path(project, location, queue):
        return f'projects/{project}/locations/{location}/queues/{queue}'

    @classmethod
    def task_path(cls, project, location, queue, task):
        return cls.queue_path(project, location, queue) + f'/tasks/{task}'

    def create_task(self, *, parent, task, **_kwargs):
        name = task.name.rsplit('/', 1)[1] if task.name else f'unnamed-{os.getpid()}-{time.time_ns()}'
        path = '/' + str(task.http_request.url).split('/', 3)[3]
        at = task.schedule_time.timestamp() if task.schedule_time else None
        if not self.queue.create(name, parent.rsplit('/', 1)[1], path, json.loads(task.http_request.body), at):
            raise AlreadyExists(name)
        return task

    def get_task(self, *, name=None, request=None, **_kwargs):
        name = (name or request['name']).rsplit('/', 1)[1]
        if not any(row['name'] == name and not row['done'] for row in self.queue.rows()):
            raise cloud_tasks.NotFound(name)
        return name


def _notes(_uid, _language, conversation, *_args, **_kwargs):
    said = ' '.join(segment.text for segment in conversation.transcript_segments)
    return Structured(title='Invented notes', overview=f'{len(said.split())} words'), False


def _no_memories(_uid, conversation, **_kwargs):
    return ConversationMemoryExtractionResult(
        count=0, source=source_for_conversation(conversation), path=PATH_CANONICAL
    )


async def _nothing_async(*_args, **_kwargs):
    return None


def _nothing(*_args, **_kwargs):
    return None


def _heard_spans(pcm: bytes) -> list[dict]:
    spans = recordings.speech(np.frombuffer(pcm, dtype='<i2'))
    return [{'start': start, 'end': end, 'duration': end - start} for start, end in spans]


def install_models() -> None:
    """The models and outside services no test can run. Called once, before any fork."""
    processing._get_structured = _notes
    processing._extract_memories_canonical = _no_memories
    processing.assign_conversation_to_folder = lambda *_args, **_kwargs: (None, 0.0, 'invented')
    processing.conversation_created_webhook = _nothing_async
    for name in ('trigger_conversation_apps', 'save_structured_vector', '_save_action_items', 'update_goal_progress'):
        setattr(processing, name, _nothing)
    finalizer.trigger_external_integrations = _nothing_async
    v3_models.outline = lambda *_args, **_kwargs: ONE_CONVERSATION
    v3_models.background_outline = _nothing_async
    v3_models.live_title = lambda *_args, **_kwargs: 'Invented title'
    local_vad.offline_pcm_speech_segments = _heard_spans
    go_session.fetch_id_token = lambda *_args, **_kwargs: 'local-identity'
    remote_scheduler.fetch_id_token = lambda *_args, **_kwargs: 'local-identity'
    compute_client.fetch_id_token = lambda *_args, **_kwargs: 'local-identity'
    cloud_tasks.id_token.verify_oauth2_token = lambda _token, _request, audience=None, **_kwargs: {
        'email': production.WORKER,
        'email_verified': True,
        'aud': audience,
    }


def _ask_admission(request, timeout=9):
    # The spend check is another service's; the bench serves it over plain HTTP on loopback.
    target = os.environ['OMI_BENCH_ADMISSION_URL'] + request.full_url.removeprefix(production.ORIGIN)
    local = urllib.request.Request(target, data=request.data, headers=dict(request.header_items()), method='POST')
    return urllib.request.urlopen(local, timeout=timeout)


def install_process(state: Path, fault: dict | None) -> Effects:
    """This process's connections, with its one fault. Called in the child."""
    effects = Effects(fault)
    FirestoreClient.commit = effects.around(FirestoreClient.commit)
    LocalBlob.upload_from_string = effects.around(LocalBlob.upload_from_string)
    LocalBlob.delete = effects.around(LocalBlob.delete)
    httpx.Client.send = effects.around(httpx.Client.send, httpx.ReadTimeout)
    queue = TaskQueue(state / 'tasks')
    queue.create = effects.around(queue.create)
    cloud_tasks._tasks_client = BenchTasks(queue)
    pump_module.compute_client_from_env = lambda: compute_client.ComputeClient(
        production.ORIGIN, production.ORIGIN, 'prod', token=lambda: 'local-identity', send=_ask_admission
    )
    return effects


# --- The person and their app -----------------------------------------------------------------------------------


def _request(method: str, path: str, uid: str | None = None, headers=None, **kwargs) -> tuple[int, object]:
    """One HTTP request to the real application, without its startup jobs."""

    async def send():
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url=production.ORIGIN, timeout=120) as client:
            token = production.ADMIN_KEY + uid if uid else 'local-identity'
            answer = await client.request(method, path, headers={'Authorization': f'Bearer {token}', **(headers or {})}, **kwargs)
            try:
                return answer.status_code, answer.json()
            except ValueError:
                return answer.status_code, answer.text[:300]

    return asyncio.run(send())


def _at(seconds: float) -> datetime:
    return datetime.fromtimestamp(seconds, timezone.utc)


def open_go_intake(is_open: bool = True) -> None:
    """The operator's switch between Go Batch and Python Batch, as production stores it."""
    cohorts = get_firestore_client().collection('rollout_cohorts')
    cohorts.document('go-batch-intake').set({'schema_version': 1, 'environment': 'prod', 'open': is_open})
    percents = {'batch-pipeline': 100, 'legacy-sync': 100, 'go-batch-bucket-percent': 100 if is_open else 0}
    cohorts.document('_ramp').set(
        {
            'schema_version': 1,
            'revision': int(time.monotonic() * 1000),
            'envs': {'prod': {'percents': percents, 'legacy_sync': 'dark'}},
        }
    )


def seed_user(uid: str) -> None:
    user = get_firestore_client().collection('users').document(uid)
    user.set(
        {
            'id': uid,
            'language': 'en',
            'private_cloud_sync_enabled': True,
            'data_protection_level': 'enhanced',
            'transcription_preferences': {'uses_custom_stt': False, 'single_language_mode': True},
            'subscription': {'plan': 'unlimited', 'status': 'active'},
        }
    )
    user.collection('fair_use_state').document('current').set({'stage': 'none'})
    client_capability.note_capable(uid)


def start_live(uid: str, conversation_id: str, start: int) -> dict:
    lifecycle.create_in_progress_conversation(
        uid,
        {
            'id': conversation_id,
            'created_at': _at(start),
            'started_at': _at(start),
            'finished_at': _at(start),
            'source': 'omi',
            'language': 'en',
            'client_device_id': DEVICE,
            'structured': Structured().model_dump(),
            'transcript_segments': [],
            'private_cloud_sync_enabled': True,
            'status': 'in_progress',
            'data_protection_level': 'enhanced',
        },
    )
    row = _conversation(uid, conversation_id).get().to_dict() or {}
    return {key: row.get(key) for key in ('record_lane_owner', 'recording')}


def _conversation(uid, conversation_id):
    users = get_firestore_client().collection('users')
    return users.document(uid).collection('conversations').document(conversation_id)


def caption_live(uid: str, conversation_id: str, recording: dict, end: int) -> bool:
    """The listen socket's write of the live words so far, one line per speaker turn."""
    said = recordings.Recording(**{**recording, 'voices': tuple(recording['voices'])})
    lines: list[dict] = []
    for second in range(end):
        voice = said.voices[second]
        if not voice:
            continue
        text = recordings.word(said.number, second)
        if lines and lines[-1]['speaker_id'] == voice - 1 and lines[-1]['end'] == second:
            lines[-1].update(end=second + 1, text=lines[-1]['text'] + ' ' + text)
        else:
            line = TranscriptSegment(text=text, speaker=f'SPEAKER_{voice - 1:02d}', is_user=False, start=second, end=second + 1)
            lines.append({**line.model_dump(), 'id': f'{conversation_id}-{second}', 'speaker_id': voice - 1})
    return conversations_db.update_conversation_segments(uid, conversation_id, lines, finished_at=_at(said.start + end))


def save_live_audio(uid: str, conversation_id: str, recording: dict, start: int, end: int, session: str) -> None:
    """The pusher's storage pass for some seconds of a live recording."""
    said = recordings.Recording(**{**recording, 'voices': tuple(recording['voices'])})
    record_audio.set_record_upload_pending(uid, conversation_id, session, True)
    paths = omi_storage.upload_audio_chunks_batch(
        [{'data': said.pcm(start, end), 'timestamp': float(said.start + start)}], uid, conversation_id, 'enhanced'
    )
    _conversation(uid, conversation_id).update({'finished_at': _at(said.start + end)})  # the listen socket's write
    PusherAudioProjection(uid, on_refresh=_nothing).refresh(conversation_id, paths, force=True)


def close_live(uid: str, conversation_id: str, sessions: list[str]) -> str | None:
    """The pusher's drain at the end of a socket: release its tokens, then seal."""
    for session in sessions:
        record_audio.set_record_upload_pending(uid, conversation_id, session, False)
    refused = record_audio.seal_record_audio(uid, conversation_id)
    return str(refused) if refused else None


def end_live(uid: str, conversation_id: str) -> tuple:
    return _request('POST', f'/v1/conversations/{conversation_id}/finalize', uid)


def upload(uid: str, recording: dict) -> tuple:
    """The phone's offline upload: one recording, uncompressed, named by its first second."""
    said = recordings.Recording(**{**recording, 'voices': tuple(recording['voices'])})
    pcm = said.pcm()
    framed = b''.join(struct.pack('<I', 320) + pcm[at : at + 320] for at in range(0, len(pcm), 320))
    name = f'audio_omi_pcm16_16000_1_fs160_{said.start}.bin'
    return _request(
        'POST',
        '/v2/sync-local-files',
        uid,
        headers={'X-App-Platform': 'ios', 'X-Device-Id-Hash': DEVICE},
        files=[('files', (name, framed, 'application/octet-stream'))],
    )


def upload_status(uid: str, job_id: str) -> tuple:
    return _request('GET', f'/v2/sync-local-files/{job_id}', uid)


def delete(uid: str, conversation_id: str) -> tuple:
    return _request('DELETE', f'/v1/conversations/{conversation_id}', uid)


def set_storage(uid: str, allowed: bool) -> tuple:
    return _request('POST', f'/v1/users/private-cloud-sync?value={str(allowed).lower()}', uid)


def serve_admission(port: int) -> None:
    """The intake role's web server, for the worker's spend check."""
    uvicorn.run(app, host='127.0.0.1', port=port, lifespan='off', log_level='warning')


# --- Production's own processes ---------------------------------------------------------------------------------


def _warm() -> None:
    """A serving process has read the routing switches before any one recording reaches it."""
    runtime_percent.ramp_snapshot()
    runtime_percent.go_intake_open()


def drain_records() -> bool:
    _warm()

    async def run():
        with serving.batch_privacy_attempt():
            service = serving.serving_for_stage('prod')
            return await live.drain_recordings(service.store, provider_outbox_factory=lambda: None)

    return asyncio.run(run())


def serve() -> None:
    """One pass of the serving role's loops, and its projection outbox until it is quiet."""
    _warm()

    async def run():
        service = serving.serving_for_stage('prod')
        await service.reconcile_async(recover_quarantine=True, periodic=True, run_held_expiry=False)
        for _ in range(200):
            tasks = [task for task in asyncio.all_tasks() if task is not asyncio.current_task()]
            if not tasks:
                break
            await asyncio.wait(tasks, timeout=0.1)

    asyncio.run(run())


class _Words:
    def transcribe_batch(self, samples, _biasing=None, *, before_launch=None):
        if before_launch is not None:
            before_launch()
        return [recordings.words(window) for window in samples]


def _load_worker(artifacts):
    """The real ``PipelineWorker`` over the invented recognizer, voice detector and diarizer."""
    config = provider_config()
    staged = StagedAudio(partial(fetch_session_audio, artifacts))
    return gpu_pipeline.PipelineWorker(
        decode=staged.decode,
        vad=recordings.speech,
        words_providers={config.words: _Words()},
        recover_words=lambda samples, _seconds, **_kwargs: recordings.words(samples),
        diarizers={config.diarizer: lambda samples: {'turns': recordings.turns(samples)}},
        persist=artifacts.persist_result,
        config=config,
        stream_of=staged.stream,
        language_of=staged.language,
    )


def gpu(flights: int = 1) -> int:
    """The GPU worker takes work from both queues, transcribes it and reports back."""
    store = FirestoreStore(production.NAMESPACE)
    artifacts = create_artifact_store(store, create_storage_client(), 'staging', production.SECRET.encode())

    async def run():
        endpoint = (os.environ['OMI_BENCH_GO_URL'], production.ORIGIN)
        config = provider_config()
        timings = StageTimings(CollectorRegistry())
        worker = _load_worker(artifacts)
        worker.timings = timings
        pump = remote_scheduler.mixed_pump_factory(artifacts, *endpoint)(
            Scheduler(store),
            SynchronizedWorker(worker, synchronize=lambda: None, timings=timings),
            timings=timings,
            batch_size=config.batch_size,
            capacity=lambda: PoolCapacity(
                observed_at=time.time(), available_slots=config.batch_size, max_item_seconds=config.max_unit_seconds
            ),
            inline_metrics=False,
        )
        return sum([await pump.run_once() for _ in range(flights)])

    return asyncio.run(run())


def deliver(task: dict) -> tuple:
    """Cloud Tasks hands one task to its route."""
    headers = {
        'X-CloudTasks-TaskName': task['name'],
        'X-CloudTasks-QueueName': task['queue'],
        'X-CloudTasks-TaskRetryCount': str(task['deliveries']),
    }
    return _request('POST', task['path'], headers=headers, json=task['payload'])


def sweep_cards() -> object:
    return asyncio.run(v3_service.sweep())


# --- What the person sees ---------------------------------------------------------------------------------------


def look(uid: str) -> dict:
    """Home, each card on it, and the sound each card plays, all through the app's own routes."""
    status, home = _request(
        'GET',
        '/v1/conversations?include_discarded=false&limit=50&offset=0&statuses=',
        uid,
        headers={'X-Omi-Home-Ownership': '1', 'X-Omi-Home-Page-Mode': 'auto'},
    )
    cards = home if isinstance(home, list) else []
    seen = []
    for card in cards:
        code, full = _request('GET', f"/v1/conversations/{card['id']}", uid)
        seen.append({'home': card, 'status': code, 'card': full, 'audio': _playable(uid, card['id'])})
    rows = [
        {'id': row.id, **(row.to_dict() or {})}
        for row in get_firestore_client().collection('users').document(uid).collection('conversations').stream()
    ]
    return {'status': status, 'cards': seen, 'error': None if isinstance(home, list) else home, 'rows': rows}


def _playable(uid: str, conversation_id: str) -> object:
    return _request('GET', f'/v1/sync/audio/{conversation_id}/urls', uid)
