"""Batch custody replay: per-unit language -> GPU worker -> quarantine -> quarantine recovery -> projection.

Production path for one batch unit: intake classifies the unit's language (``intake._classify_unit`` ->
``batch_language.resolve_language``), freezes the proof inside the staged WAV and admits the job. A GPU
``PipelineWorker`` refuses a unit whose frozen language Parakeet cannot serve (``unsupported_language``) or fails
one Parakeet answers empty (``empty_asr``); the pump hands the failure to the scheduler, which quarantines the
job. On ``backend-integration`` the ``QuarantineRecovery`` then sends the unit to a multilingual vendor (Modulate
Velma ``multi``; Soniox for a guarded unit Velma answers empty) and settles its words, labelled
``words_provider='legacy_sync'`` (Velma) or ``'soniox'``, which ``projection_segments`` copies onto every segment.

This driver runs that path synchronously, in process, with no emulator:

| Step | Here | Production code? |
|---|---|---|
| Per-unit language | ``batch_language.resolve_language(input, unit_wav, surface='batch')`` and intake's ``_frozen_language_proof``; the vendor LID answer from ``LidCache`` (per probe WAV sha) | yes; the LID answer is a cassette |
| Native record proof (``language_source='record'``) | ``record_language.classify_wav``: vendor LID and the self gate per 30 s window, ``und`` on any refusal | yes; LID from ``LidCache``, the self gate from ``SelfLidCache`` (top-1 only) |
| Frozen intake context | ``utils.batch_pipeline.audio.with_context`` on the unit WAV | yes |
| Guarded-unit provider route | intake's ``_guarded_unit_route`` / ``_guarded_unit_enqueue`` into ``admit`` | yes |
| Provider stage | real ``ProviderSttStage.run`` (strict VAD, one Velma call, validation, quarantine on failure) | yes; Velma is a cassette keyed apart from recovery's, funding allows |
| Admission | ``database.batch_pipeline_intake.admit`` into ``SimStore`` (the real privacy fence over ``StrictFirestore``) | yes; store is in memory |
| Lease, publish, quarantine | ``Scheduler`` + ``Pump.run_once`` | yes |
| Worker | real ``PipelineWorker`` with ``StagedAudio`` (decode + frozen language) | yes |
| Worker VAD | ``utils.stt.local_vad`` Silero | stand-in: production uses GPU pyannote VAD |
| Worker words | the unit's cassette words (``CassetteWords``) | stand-in for Parakeet |
| Recovery | real ``QuarantineRecovery.recover``: guard rules, strict VAD, ``recovery_recognizers.transcribe``, second provider, silence closure | yes |
| Recovery vendors | ``pre_recorded.modulate_prerecorded_from_bytes`` and ``soniox_batch.transcribe`` replaced by ``VendorCassette`` (sha256 of the exact bytes sent); a Velma body is parsed by the product's ``modulate_batch_words`` | cassette |
| Encrypted artifacts | in memory (``_Artifacts``): the staged WAV with its intake context, worker and recovery payloads | stand-in |
| Projection | real ``build_incoming`` and Home writers on the settled payload | yes |

Each stage runs under its production service env from ``deploy/runtime_env.yaml`` (intake: ``backend-sync``;
worker: gke ``parakeet``; recovery: ``backend-integration``) plus the lab pins in :data:`LAB_PINS`, reported in
``CustodyResult.env``. Policy resolves from those flags hermetically (never the rollout cache).
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import hashlib
import json
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Iterator, Mapping, Optional, Sequence
from unittest.mock import patch

from testing.pipeline_lab.cassette.adapters import modulate_card_usd, pcm16_to_wav
from testing.pipeline_lab.cassette.format import Cassette, CassetteKey, Word, speaker_turns
from testing.pipeline_lab.cassette.player import SpanSource
from testing.pipeline_lab.lanes.audio import seconds
from testing.pipeline_lab.lanes.batch import LAB_UID, CassetteWords, silero_vad

DRIVER = 'batch_custody_v1'
BACKEND = Path(__file__).resolve().parents[3]
RUNTIME_ENV = BACKEND / 'deploy' / 'runtime_env.yaml'
FIXTURE_VENDOR = Path(__file__).resolve().parents[1] / 'scenario' / 'fixtures' / 'stt_vendor'
RECORD_COMMAND = '--stt record-vendor --stt-budget-usd <cap>'
VENDOR_SECRET_FILE_ENV = 'OMI_PIPELINE_LAB_LID_KEY_FILE'  # the Modulate key serves LID and Velma
STAGE_SERVICES = {'intake': 'backend-sync', 'worker': 'parakeet', 'recovery': 'backend-integration'}
LAB_PINS = {
    # The local self-gate model is not loaded in the lab; production runs it as a shadow only.
    'STT_PRERECORDED_LANGUAGE_GATE_SHADOW': 'false',
    # Synthetic owners have no subscription ledger; never consult real funding.
    'STT_CAP_DISPATCH_ENFORCEMENT': 'false',
    'STT_CAP_OFFLINE_ENFORCEMENT': 'false',
    # A value left in the shell must not turn an experiment on; a scenario arm sets it explicitly.
    'OMI_RELIABILITY_EXPERIMENTS': '',
    'OMI_ENV_STAGE': 'dev',
    'BATCH_PIPELINE_ENABLED': 'true',
    'BATCH_PIPELINE_PERCENT': '100',
    # Cassette turns are on the unit clock; compaction would re-time samples (as the batch lane).
    'BATCH_PIPELINE_DIARIZE_SPEECH_ONLY_ENABLED': 'false',
}
PRODUCTION_STEPS = [
    'batch_language.resolve_language',
    'intake._frozen_language_proof',
    'audio.with_context',
    'batch_pipeline_intake.admit',
    'Scheduler+Pump.run_once',
    'PipelineWorker(StagedAudio)',
    'QuarantineRecovery.recover',
    'recovery_recognizers.transcribe',
    'pre_recorded.modulate_batch_words',
    'build_incoming',
    'apply_at_write',
    'planner.build',
]
SIMULATED_STEPS = [
    'lid(LidCache cassette)',
    'vad(local silero, prod: gpu pyannote)',
    'asr(cassette words, prod: parakeet)',
    'diarization(cassette speaker labels)',
    'recovery vendors(VendorCassette)',
    'artifacts(in memory)',
    'provider-stage funding(allow) and outbox(in process)',
]


class VendorMiss(BaseException):
    """No recorded vendor answer for these exact bytes (or no way to record one).

    A ``BaseException`` on purpose: recovery treats any ``Exception`` from a recognizer as a provider failure
    and carries on (a second provider, a held unit), which would turn a missing cassette into a plausible but
    invented outcome. A miss must stop the replay instead.
    """


# --------------------------------------------------------------------------- vendor cassette
class VendorCassette:
    """``<root>/stt_vendor/<provider>-<sha256 of the exact request audio>.json``, else committed fixtures.

    Velma rows keep the raw 2xx body, so the product's parser (and any filter added to it) runs on replay.
    Soniox rows keep the client's parsed return value (its parser is inside the client).
    """

    def __init__(
        self,
        root: Optional[Path] = None,
        *,
        record: bool = False,
        ledger: Any = None,
        secret_file: Optional[str] = None,
        fixtures: Optional[Path] = FIXTURE_VENDOR,
    ):
        self.directory = Path(root) / 'stt_vendor' if root is not None else None
        self.fixtures = fixtures
        self.record = record
        self.ledger = ledger
        self.secret_file = secret_file
        self.served: list[dict[str, Any]] = []

    @staticmethod
    def digest(audio: bytes) -> str:
        return hashlib.sha256(audio).hexdigest()

    def _paths(self, provider: str, digest: str) -> list[Path]:
        name = f'{provider}-{digest}.json'
        return [d / name for d in (self.directory, self.fixtures) if d is not None]

    def lookup(self, provider: str, audio: bytes) -> Optional[dict]:
        digest = self.digest(audio)
        for path in self._paths(provider, digest):
            if path.exists():
                row = json.loads(path.read_text(encoding='utf-8'))
                self.served.append({'provider': provider, 'digest': digest[:12], 'source': path.parent.name})
                return row
        return None

    def miss(self, provider: str, audio: bytes) -> VendorMiss:
        return VendorMiss(
            f'no recorded {provider} answer for request audio {self.digest(audio)[:12]} '
            f'({len(audio)} bytes); record it with {RECORD_COMMAND} and {VENDOR_SECRET_FILE_ENV} set'
        )

    def _save(self, provider: str, audio: bytes, row: dict) -> None:
        from testing.pipeline_lab.store import private_write_text

        if self.directory is None:
            raise VendorMiss('recording a vendor answer needs a lab root')
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        private_write_text(self.directory / f'{provider}-{self.digest(audio)}.json', json.dumps(row))
        self.served.append({'provider': provider, 'digest': self.digest(audio)[:12], 'source': 'recorded'})

    def modulate(self, original: Callable) -> Callable:
        """Replacement for ``pre_recorded.modulate_prerecorded_from_bytes`` (same signature)."""
        from utils.stt import pre_recorded

        def replay(
            audio_bytes,
            sample_rate=16000,
            diarize=True,
            attempts=0,
            return_language=False,
            language=None,
            *,
            language_hint=None,
        ):
            row = self.lookup('modulate', audio_bytes)
            if row is None:
                row = self._record_modulate(
                    original, audio_bytes, sample_rate, diarize, attempts, language, language_hint
                )
            return pre_recorded.modulate_batch_words(row['body'], return_language, language)

        return replay

    def _record_modulate(self, original, audio_bytes, sample_rate, diarize, attempts, language, language_hint) -> dict:
        from utils.stt import pre_recorded

        if not self.record:
            raise self.miss('modulate', audio_bytes)
        if self.ledger is None:
            raise VendorMiss('recording a Velma answer needs --stt-budget-usd (the spend cap)')
        if not self.secret_file:
            raise VendorMiss(f'recording a Velma answer needs {VENDOR_SECRET_FILE_ENV} (a 0600 key file)')
        usd = modulate_card_usd(seconds(audio_bytes[44:]), with_lid=False)
        reservation = self.ledger.reserve(usd, purpose='custody:velma')
        bodies: list[Any] = []
        parse = pre_recorded.modulate_batch_words

        def capture(result, return_language, lang):
            bodies.append(result)
            return parse(result, return_language, lang)

        key = Path(self.secret_file).read_text(encoding='utf-8').strip()
        try:
            with patch.dict(os.environ, {'MODULATE_API_KEY': key}), patch.object(
                pre_recorded, 'modulate_batch_words', capture
            ):
                original(
                    audio_bytes,
                    sample_rate=sample_rate,
                    diarize=diarize,
                    attempts=attempts,
                    return_language=True,
                    language=language,
                    language_hint=language_hint,
                )
        except BaseException:
            # A sent request may still be billed: keep it against the cap.
            self.ledger.settle(reservation, usd)
            raise
        self.ledger.settle(reservation, usd)
        row = {'provider': 'modulate', 'endpoint': 'velma-2-stt-batch', 'body': bodies[0]}
        self._save('modulate', audio_bytes, row)
        return row

    def modulate_async(self, original: Callable, *, provider: str = 'modulate_provider') -> Callable:
        """Replacement for ``modulate_batch.modulate_batch_async`` (the provider stage's Velma call).

        Its rows are keyed apart from recovery's (``provider``): production calls Velma once in the provider
        stage and again in recovery for the same bytes, and the two answers can differ.
        """
        from utils.stt import pre_recorded
        from utils.stt.modulate_batch import ModulateBatchError

        async def replay(audio_bytes, *, language=None, diarize=True, client=None, mark_fallback=False, **options):
            row = self.lookup(provider, audio_bytes)
            if row is None:
                if not self.record:
                    raise self.miss(provider, audio_bytes)
                row = await self._record_modulate_async(original, provider, audio_bytes, language, diarize, options)
            if 'error' in row:
                raise ModulateBatchError(row['error'])
            return pre_recorded.modulate_batch_words(row['body'], True, language)

        return replay

    async def _record_modulate_async(self, original, provider, audio_bytes, language, diarize, options) -> dict:
        from utils.stt import pre_recorded
        from utils.stt.modulate_batch import ModulateBatchError

        if self.ledger is None:
            raise VendorMiss('recording a Velma answer needs --stt-budget-usd (the spend cap)')
        if not self.secret_file:
            raise VendorMiss(f'recording a Velma answer needs {VENDOR_SECRET_FILE_ENV} (a 0600 key file)')
        usd = modulate_card_usd(seconds(audio_bytes[44:]), with_lid=False)
        reservation = self.ledger.reserve(usd, purpose=f'custody:{provider}')
        bodies: list[Any] = []
        parse = pre_recorded.modulate_batch_words

        def capture(result, return_language, lang):
            bodies.append(result)
            return parse(result, return_language, lang)

        key = Path(self.secret_file).read_text(encoding='utf-8').strip()
        row: dict[str, Any]
        try:
            with patch.dict(os.environ, {'MODULATE_API_KEY': key}), patch.object(
                pre_recorded, 'modulate_batch_words', capture
            ):
                await original(audio_bytes, language=language, diarize=diarize, **options)
            row = {'provider': provider, 'endpoint': 'velma-2-stt-batch', 'body': bodies[0]}
        except ModulateBatchError as error:
            row = {'provider': provider, 'endpoint': 'velma-2-stt-batch', 'error': error.kind}
        finally:
            self.ledger.settle(reservation, usd)  # a sent request may be billed whatever it answered
        self._save(provider, audio_bytes, row)
        return row

    def soniox_async(self) -> Callable:
        """Replacement for ``soniox_batch.transcribe_async``: replay only, like :meth:`soniox`."""
        replay = self.soniox()

        async def replay_async(audio, duration, **options):
            return replay(audio, duration, **options)

        return replay_async

    def soniox(self) -> Callable:
        """Replacement for ``soniox_batch.transcribe``; replay only (no list price is on file to cap recording)."""

        def replay(audio, duration, **_options):
            row = self.lookup('soniox', audio)
            if row is None:
                raise self.miss('soniox', audio)
            words, language = row['result']
            return words, language

        return replay


# --------------------------------------------------------------------------- LID replay
_RECORDING = threading.local()


@contextlib.contextmanager
def lid_replay(lid) -> Iterator[None]:
    """Serve ``batch_language._detect`` from a ``LidCache`` keyed by the probe WAV the product cut."""
    from utils.stt import batch_language

    original = batch_language._detect  # pyright: ignore[reportPrivateUsage]

    def replay(audio, *, before_probe=None, **audio_options):
        if getattr(_RECORDING, 'active', False):
            return original(audio, before_probe=before_probe, **audio_options)  # LidCache._detect while recording
        body, probe_seconds = batch_language.probe_wav(audio, **audio_options)
        if before_probe is not None and not before_probe():
            return batch_language.LanguageDecision('und', 0.0, 'unavailable'), 'skipped'
        _RECORDING.active = True
        try:
            decision = lid.decision_for_probe(body, probe_seconds)
        finally:
            _RECORDING.active = False
        return decision, 'accepted'

    with patch.object(batch_language, '_detect', replay):
        yield


@contextlib.contextmanager
def self_gate_replay(self_lid) -> Iterator[None]:
    """Serve ``language_gate.self_detect`` from a ``SelfLidCache`` (Whisper-base top-1 per window WAV).

    Stand-in: the cache keeps only the top-1 language, so ``p_supported`` is 1 for a Parakeet language and 0
    otherwise; production's hosted gate also needs its probability over the floor.
    """
    if self_lid is None:
        yield
        return
    from config.prerecorded_language import language_class
    from utils.stt import batch_language, language_gate

    def replay(probe, *, surface):
        language = self_lid.language(probe)
        _, probe_seconds = batch_language.probe_wav(probe)
        supported = 1.0 if language_class(language) == 'supported' else 0.0
        return language_gate.SelfVerdict(language, 1.0, supported, probe_seconds)

    with patch.object(language_gate, 'self_detect', replay):
        yield


class _AllowGuard:
    """``ServingLanguageProbeGuard`` stand-in: the lab owner's probes are always authorized."""

    def __call__(self) -> bool:
        return True

    def raise_if_denied(self) -> None:
        return None


# --------------------------------------------------------------------------- env
def stage_env(stage: str, overrides: Optional[Mapping[str, str]] = None, *, environment: str = 'prod') -> dict:
    """The stage's production service env (plain values only) plus the lab pins and the arm's overrides."""
    from testing.pipeline_lab.stack.runtime_env import overlay_from_runtime_env

    import logging

    previous = logging.root.manager.disable
    logging.disable(logging.WARNING)  # config_value_unrecognized warnings for keys the lab does not read
    try:
        overlay, _ = overlay_from_runtime_env(
            RUNTIME_ENV, environment=environment, service=STAGE_SERVICES[stage], owner_uid=None, live_env=None
        )
    finally:
        logging.disable(previous)
    return {**overlay['env'], **LAB_PINS, **dict(overrides or {})}


@contextlib.contextmanager
def _stage(env: Mapping[str, str]) -> Iterator[None]:
    from database import batch_pipeline_policy as policy_store
    from config.policy import resolve_stage_policy

    def hermetic(uid, stage, *, flags=None, obligation=None):
        return resolve_stage_policy(uid, stage, flags=dict(env) if flags is None else flags, obligation=obligation)

    with patch.dict(os.environ, dict(env)), patch.object(policy_store, 'resolve_stage_policy', hermetic):
        yield


# --------------------------------------------------------------------------- artifacts stand-in
class _Artifacts:
    """Encrypted-object store stand-in: the staged unit WAV (with its intake context) and result payloads."""

    def __init__(self):
        self.audio: dict[str, bytes] = {}
        self.objects: dict[str, dict] = {}
        self.stage_of: dict[str, str] = {}
        self.phase = 'recovery'  # who persists through persist_recovery_result: 'provider' or 'recovery'

    def fetch_audio(self, item, *, read_budget=None, confirm_retained_digest=False) -> bytes:
        return self.audio[item.segment_id]

    def persist_worker(self, item, payload) -> str:
        uri = f'lab://result/{item.segment_id}'
        self.objects[uri], self.stage_of[uri] = payload, 'worker'
        return uri

    def recover_result(self, item, token):
        uri = f'lab://recovery/{item.segment_id}/{token}'
        return (uri, self.load_result(item, uri)) if uri in self.objects else None

    def persist_recovery_result(self, item, payload, token) -> str:
        uri = f'lab://recovery/{item.segment_id}/{token}'
        self.objects[uri], self.stage_of[uri] = payload, self.phase
        return uri

    def load_result(self, item, uri) -> dict:
        return self.objects[uri]


# --------------------------------------------------------------------------- driver
class _PaddedRetry:
    """``ParakeetWords.recover_empty``'s contract (one full-unit retry) answered from the unit's cassette words."""

    def __init__(self, words: CassetteWords):
        self.words = words
        self.calls = 0

    def __call__(self, samples, max_padded_seconds, *, before_dispatch=None, after_dispatch=None):
        from diarizer.batch_pipeline import padded_retry_fits, padded_retry_seconds

        if not padded_retry_fits(samples, max_padded_seconds):
            return None
        if before_dispatch is not None and not before_dispatch():
            return None
        self.calls += 1
        if after_dispatch is not None:
            after_dispatch(padded_retry_seconds(samples))
        return self.words.transcribe_batch([samples])[0]


@dataclass(frozen=True)
class CustodyUnit:
    """One batch unit: its PCM16 and the worker recognizer's words for it (Parakeet stand-in, unit clock)."""

    pcm16: bytes
    words: tuple[Word, ...] = ()


@dataclass
class CustodyResult:
    conversation_id: str
    segments: list[dict] = field(default_factory=list)
    units: list[dict] = field(default_factory=list)
    env: dict = field(default_factory=dict)
    driver: dict = field(default_factory=dict)


def replay_custody(
    units: Sequence[CustodyUnit],
    *,
    lid,
    vendor: VendorCassette,
    conversation_id: str = 'lab-custody',
    input_language: str = 'multi',
    language_source: str = 'sync',
    self_lid=None,
    binding_language: Optional[str] = None,
    overrides: Optional[Mapping[str, str]] = None,
    stage_overrides: Optional[Mapping[str, Mapping[str, str]]] = None,
    vad=None,
    capture_epoch: float = 1_764_000_000.0,
    environment: str = 'prod',
) -> CustodyResult:
    """Run each unit through intake language, admission, the worker, quarantine and recovery; project the result.

    ``overrides`` apply to every stage; ``stage_overrides[stage]`` to one (``intake``, ``worker``, ``recovery``).
    ``language_source``: ``sync`` freezes intake's per-unit decision (``resolve_language``; guarded units take the
    provider stage); ``record`` freezes the native record proof (``record_language.classify_wav``: every 30 s window
    through vendor LID and the self gate, ``self_lid`` answering the gate).
    """
    from config.batch_pipeline_language import guarded_unit_provider_enabled
    from config.batch_pipeline_providers import provider_config
    from config.policy import resolve_batch_policy
    from config.prerecorded_language import language_class
    from database import batch_pipeline_intake, batch_privacy_cert
    from diarizer.batch_pipeline import PipelineWorker
    from diarizer.batch_pipeline_models import StagedAudio
    from testing.pipeline_sim.store import CustomerData, SimStore
    from utils.batch_pipeline import quarantine_recovery as recovery_module
    from utils.batch_pipeline.audio import with_context
    from utils.batch_pipeline.contracts import PoolCapacity, Priority, ProjectionBinding, WorkItem, bound_vad_receipt
    from utils.batch_pipeline.intake import (  # pyright: ignore[reportPrivateUsage]
        _frozen_language_proof,
        _guarded_unit_enqueue,
        _guarded_unit_route,
    )
    from utils.batch_pipeline import record_language
    from utils.batch_pipeline.provider_stt import ProviderSttStage
    from utils.stt import allowance_watch, modulate_batch
    from utils.batch_pipeline.projection import build_incoming
    from utils.batch_pipeline.pump import Pump
    from utils.batch_pipeline.quarantine_recovery import QuarantineRecovery
    from utils.batch_pipeline.scheduler import Scheduler
    from utils.stt import pre_recorded, soniox_batch
    from utils.stt.batch_language import resolve_language

    envs = {
        stage: stage_env(
            stage, {**dict(overrides or {}), **dict((stage_overrides or {}).get(stage) or {})}, environment=environment
        )
        for stage in STAGE_SERVICES
    }
    result = CustodyResult(
        conversation_id=conversation_id,
        env={
            'services': dict(STAGE_SERVICES),
            'lab_pins': dict(LAB_PINS),
            'overrides': dict(overrides or {}),
            'stage_overrides': {k: dict(v) for k, v in (stage_overrides or {}).items()},
        },
        driver={'name': DRIVER, 'production': PRODUCTION_STEPS, 'simulated': SIMULATED_STEPS},
    )
    customer = CustomerData()
    customer.add_user(LAB_UID)
    store = SimStore(customer)
    artifacts = _Artifacts()
    content_id = f'lab-content-{conversation_id}'
    job_id = f'bp_lab-{conversation_id}'
    sources: dict[str, SpanSource] = {}
    turns: dict[str, list[dict]] = {}
    items: list[WorkItem] = []
    reports: dict[str, dict] = {}
    unit_enqueues: dict[str, Callable] = {}

    # Intake: per-unit language through product code, frozen into the staged WAV.
    if language_source not in {'sync', 'record'}:
        raise ValueError("language_source is 'sync' (upload intake) or 'record' (native record proof)")
    if language_source == 'record' and self_lid is None:
        raise ValueError('the native record proof needs a self-gate cassette (SelfLidCache)')
    with _stage(envs['intake']), lid_replay(lid), self_gate_replay(self_lid):
        generation = customer.check(LAB_UID, ())
        policy = resolve_batch_policy(LAB_UID, flags=envs['intake'])
        offset = 0.0
        for index, unit in enumerate(units):
            segment_id = hashlib.sha256(f'{content_id}:{index}'.encode()).hexdigest()
            duration = seconds(unit.pcm16)
            wav = pcm16_to_wav(unit.pcm16)
            item = WorkItem(
                segment_id,
                LAB_UID,
                round(capture_epoch + offset, 3),
                f'lab://audio/{segment_id}',
                duration,
                Priority.FRESH,
                unit_kind='conversation',
                conversation_id=conversation_id,
                privacy_generation=generation,
                requires_compute_admission=False,
            )
            offset += duration
            report = {'unit': index, 'segment_id': segment_id[:12], 'seconds': round(duration, 3)}
            reports[segment_id] = report
            result.units.append(report)
            if language_source == 'record':
                # A native record with an auto pin: every 30 s window must pass vendor LID and the self gate,
                # else the unit freezes 'und' for the worker barrier and multilingual recovery.
                proof = asyncio.run(record_language.classify_wav(item, wav, _AllowGuard()))
                report['lid'] = {'language': proof['stt_language'], 'evidence': proof['stt_language_evidence']}
            else:
                decision = resolve_language(input_language, wav, surface='batch')
                proof = _frozen_language_proof(input_language, decision)
                report['lid'] = {'language': decision.language, 'evidence': decision.evidence}
            report['frozen_language'] = proof['stt_language']
            if (
                language_source == 'sync'
                and guarded_unit_provider_enabled()
                and language_class(proof['stt_language']) != 'supported'
            ):
                # Intake's guarded-unit route (legacy sync is dark in production, so the vendor table applies).
                route = _guarded_unit_route(proof['stt_language'], LAB_UID, policy, True)
                unit_enqueues[segment_id] = _guarded_unit_enqueue(route, _Outbox(), {})
                report['route'] = f'{route.stt_route}:{route.provider_service}'
            artifacts.audio[segment_id] = with_context(
                wav,
                {
                    'owner_id': LAB_UID,
                    'job_id': job_id,
                    'content_id': content_id,
                    'segment_id': segment_id,
                    'capture_at': item.capture_at,
                    'source': 'omi',
                    'should_lock': False,
                    'client_device_id': None,
                    'client_platform': None,
                    'conversation_id': conversation_id,
                    'capture_coverage_runs': [],
                    **proof,
                },
            )
            sources[segment_id] = _unit_source(unit.words, duration)
            turns[segment_id] = speaker_turns(list(unit.words))
            items.append(item)
        if not items:
            return result
        binding = ProjectionBinding(
            owner_id=LAB_UID,
            job_id=job_id,
            content_id=content_id,
            segment_ids=tuple(item.segment_id for item in items),
            target_conversation_id=conversation_id,
            privacy_generation=generation,
            language=binding_language,
        )
        admitted = batch_pipeline_intake.admit(
            store,
            items,
            binding,
            time.time(),
            namespace=store.namespace,
            policy=policy,
            intake={
                'owner_id': LAB_UID,
                'content_id': content_id,
                'segment_ids': list(binding.segment_ids),
                'total_audio_seconds': sum(item.duration_seconds for item in items),
                'lane': 'sync',
            },
            unit_enqueues=unit_enqueues,
        )
        result.driver['admission'] = admitted.get('outcome')

    # Worker: the real chain through the pump; failures quarantine through the scheduler.
    words = CassetteWords()
    current: dict[str, Optional[str]] = {'unit': None}
    with _stage(envs['worker']):
        config = provider_config()
        staged = StagedAudio(artifacts.fetch_audio)

        def decode(item):
            samples = staged.decode(item)
            words.register(item.segment_id, samples, sources[item.segment_id])
            current['unit'] = item.segment_id
            return samples

        worker = PipelineWorker(
            decode=decode,
            vad=vad or silero_vad,
            words_providers={config.words: words},
            recover_words=_PaddedRetry(words),
            diarizers={config.diarizer: lambda samples: {'turns': turns.get(current['unit'] or '', [])}},
            persist=artifacts.persist_worker,
            config=config,
            io_concurrency=1,
            gpu_lock=contextlib.nullcontext(),
            stream_of=staged.stream,
            language_of=staged.language,
        )
        pump = Pump(
            Scheduler(store, worker_id='lab-custody-worker'),
            worker,
            batch_size=1,
            capacity=lambda: PoolCapacity(observed_at=time.time(), available_slots=1, max_item_seconds=7200),
        )
        try:
            for _ in range(len(items) - len(unit_enqueues)):
                asyncio.run(pump.run_once(maintain=False))
        finally:
            if worker._io is not None:  # pyright: ignore[reportPrivateUsage]
                worker._io.shutdown(wait=True, cancel_futures=True)  # pyright: ignore[reportPrivateUsage]
        result.driver['worker_counts'] = dict(worker.counts)

    # Provider stage, then recovery of every quarantined unit, as their Cloud Tasks deliver them (API workers;
    # backend-integration's env). Velma replays from the cassette; Soniox replays or stops the run.
    with _stage(envs['recovery']), patch.object(
        pre_recorded,
        'modulate_prerecorded_from_bytes',
        vendor.modulate(pre_recorded.modulate_prerecorded_from_bytes),
    ), patch.object(
        modulate_batch, 'modulate_batch_async', vendor.modulate_async(modulate_batch.modulate_batch_async)
    ), patch.object(
        soniox_batch, 'transcribe', vendor.soniox()
    ), patch.object(
        soniox_batch, 'transcribe_async', vendor.soniox_async()
    ), patch.object(
        recovery_module, 'independent_ready', lambda: True  # production has the Soniox key and gate on
    ), patch.object(
        allowance_watch, 'enabled', lambda: False  # no free-allowance ledger for the lab owner
    ), patch.object(
        # The provider stage's vendor pre-call runs the real privacy authority over the lab's in-memory Firestore.
        batch_privacy_cert,
        'precall_for_item',
        functools.partial(_precall_in_memory, batch_privacy_cert.precall_for_item, customer.client),
    ):
        artifacts.phase = 'provider'
        stage = ProviderSttStage(store, artifacts, allowed=lambda *_: True)
        for segment_id in unit_enqueues:
            outcome = None
            for _ in range(4):  # a failover returns the unit to pending for its next delivery
                outcome = stage.run(segment_id).outcome
                if outcome not in {'deferred', 'retry'}:
                    break
            failure = _provider_failure(store.get('jobs', segment_id) or {})
            reports[segment_id]['provider'] = f'{outcome}({failure})' if failure else outcome
        artifacts.phase = 'recovery'
        recovery = QuarantineRecovery(store, artifacts)
        for item in items:
            job = store.get('jobs', item.segment_id) or {}
            if job.get('state') != 'quarantined':
                continue
            if item.segment_id not in unit_enqueues:
                reports[item.segment_id]['worker'] = _failure_of(job)
                reports[item.segment_id]['bound_worker_vad'] = bound_vad_receipt(job, job.get('worker_vad_receipt'))
            outcome = recovery.recover(item.segment_id, LAB_UID)
            failure = _recovery_failure(store.get('jobs', item.segment_id) or {})
            reports[item.segment_id]['recovery'] = f'{outcome}({failure})' if failure else outcome

    # Projection of whatever settled last for each unit.
    for item in items:
        job = store.get('jobs', item.segment_id) or {}
        report = reports[item.segment_id]
        report.setdefault('worker', '-' if item.segment_id in unit_enqueues else _failure_of(job) or 'success')
        report['state'] = job.get('state')
        uri = _result_uri(job)
        payload = artifacts.objects.get(uri) if uri else None
        if payload is None:
            report.setdefault('outcome', 'no_result')
            continue
        stage = artifacts.stage_of[uri]
        report['outcome'] = f'{stage}:{payload.get("outcome") or ("words" if payload.get("words") else "no_words")}'
        report['words_provider'] = payload.get('words_provider')
        if not payload.get('words'):
            continue
        with _stage(envs['recovery']):
            incoming = build_incoming(item, binding, payload)
            report['raw_words'] = len(payload['words'])
            report.update(_home_results(incoming))
        for segment in incoming['transcript_segments']:
            result.segments.append(
                {
                    'conversation_id': conversation_id,
                    'unit': report['unit'],
                    'start': segment['start'],
                    'end': segment['end'],
                    'text': segment['text'],
                    'words_provider': segment['stt_provider'] or 'parakeet',
                    'stage': stage,
                }
            )
    result.driver['vendor_served'] = list(vendor.served)
    return result


def _home_results(incoming):
    from datetime import timedelta
    from models.conversation import Conversation
    from utils.conversations.admission import apply_at_write
    from utils.conversations.v3 import planner

    card = Conversation(**incoming)
    apply_at_write(card, 'sync_update', user_kept=False)
    result = {'legacy_home_reason': card.home_hidden_reason}
    if incoming['transcript_segments']:
        rid = incoming['id']
        lines = [
            dict(
                conversation_id=rid,
                start=card.started_at + timedelta(seconds=seg['start']),
                end=card.started_at + timedelta(seconds=seg['end']),
                text=seg['text'],
                segment=seg,
            )
            for seg in incoming['transcript_segments']
        ]
        entry = dict(first_line=1, kind='conversation', title=card.structured.title, line='', sections=[], people=[])
        groups = [dict(lines=lines, finished=True, manual_end=False)]
        windows = planner.windows(groups, [[entry]])
        result['v3_home_reasons'] = [
            planner.build('lab', window, {rid: incoming})['home_hidden_reason'] for window in windows
        ]
    return result


def _unit_source(words: Sequence[Word], duration: float) -> SpanSource:
    key = CassetteKey('lab', DRIVER, 'multi', '', '')
    return SpanSource(Cassette(key, duration, sorted(words, key=lambda w: w.start), source='synthetic'))


def _failure_of(job: Mapping) -> Optional[str]:
    """The worker failure that quarantined the job (``stage:reason``), if any."""
    failure = job.get('worker_failure')
    if isinstance(failure, Mapping) and failure.get('reason'):
        return f"{failure.get('stage')}:{failure['reason']}"
    return None


def _precall_in_memory(precall, client, _store, item, permit=None):
    return precall(SimpleNamespace(client=client), item, permit)


def _provider_failure(job: Mapping) -> Optional[str]:
    failure = (job.get('provider_intent') or {}).get('failure')
    if isinstance(failure, Mapping) and failure.get('reason'):
        return f"{failure.get('stage')}:{failure['reason']}"
    return None


class _Outbox:
    """Provider outbox stand-in for the admission hook: the lab delivers provider units itself."""

    def enqueue(self, row_id, owner_id, payload, available_at, *, tx=None, now=None):
        from types import SimpleNamespace

        return SimpleNamespace(row_id=row_id, wake_token=f'lab-wake-{row_id}')


def _recovery_failure(job: Mapping) -> Optional[str]:
    failure = (job.get('recovery') or {}).get('failure')
    if isinstance(failure, Mapping) and failure.get('reason'):
        return f"{failure.get('stage')}:{failure['reason']}"
    return None


def _result_uri(job: Mapping) -> Optional[str]:
    result = job.get('result')
    return result.get('result_uri') if isinstance(result, Mapping) else None


# --------------------------------------------------------------------------- command line
def _cassette_index(root: Path) -> dict[str, tuple[Word, ...]]:
    """Words of every recorded STT cassette under ``root`` (``record-stt`` or a local recorder), by audio sha."""
    index: dict[str, tuple[Word, ...]] = {}
    for path in sorted((root / 'cache' / 'stt_cassette').rglob('*.json')):
        try:
            cassette = Cassette.from_json(json.loads(path.read_text(encoding='utf-8')))
        except (ValueError, KeyError, TypeError):
            continue
        index.setdefault(cassette.key.audio_sha256, tuple(cassette.words))
    return index


def _real_words(segments: Sequence[Mapping]) -> dict[str, int]:
    """Words of segments the invented-text classifier calls ``ok``, by ``<words_provider>.<stage>``."""
    from testing.pipeline_lab.scenario.invented_text import classify, word_count

    out: dict[str, int] = {}
    for segment in segments:
        if classify(str(segment.get('text') or '')) == 'ok':
            key = f"{segment.get('words_provider')}.{segment.get('stage')}"
            out[key] = out.get(key, 0) + word_count(str(segment.get('text') or ''))
    return dict(sorted(out.items()))


def _conversations(units_dir: Path) -> list[tuple[str, list[Path]]]:
    """``<dir>/<conversation>/*.wav`` (one batch unit per file, name order); a top-level WAV is its own conversation."""
    out = [(path.name, sorted(path.glob('*.wav'))) for path in sorted(units_dir.iterdir()) if path.is_dir()]
    out += [(path.stem, [path]) for path in sorted(units_dir.glob('*.wav'))]
    return [(name, files) for name, files in out if files]


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Replay a directory of unit WAVs through batch custody; print counts only (never text or ids)."""
    import argparse
    import wave

    from testing.pipeline_lab.ledger import SpendLedger
    from testing.pipeline_lab.scenario.invented_text import invented_report
    from testing.pipeline_lab.store import lab_root
    from testing.pipeline_lab.stt_routing.routing import LID_SECRET_FILE_ENV, LidCache, SelfLidCache

    parser = argparse.ArgumentParser(prog='python -m testing.pipeline_lab.lanes.custody', description=main.__doc__)
    parser.add_argument('--units', type=Path, required=True, help='private directory of 16 kHz mono unit WAVs')
    parser.add_argument('--root', type=Path, default=None, help='lab root (default $OMI_PIPELINE_LAB_ROOT)')
    parser.add_argument('--input-language', default='multi', help="the owner's declared language, or multi")
    parser.add_argument(
        '--language-source',
        choices=('sync', 'record'),
        default='sync',
        help='sync: upload intake per-unit LID; record: the native record proof (vendor LID + self gate per 30 s)',
    )
    parser.add_argument('--stt', choices=('replay', 'record-vendor'), default='replay')
    parser.add_argument('--stt-budget-usd', type=float, default=None, help='spend cap for LID and Velma recording')
    parser.add_argument('--set', action='append', default=[], metavar='KEY=VALUE', help='env for every stage (arm)')
    parser.add_argument('--out', type=Path, default=None, help='write the counts here (0600) as well')
    args = parser.parse_args(argv)
    root = lab_root(args.root)
    record = args.stt == 'record-vendor'
    if record and args.stt_budget_usd is None:
        parser.error('--stt record-vendor needs --stt-budget-usd')
    ledger = SpendLedger(root / 'custody-ledger.json', budget_usd=args.stt_budget_usd) if record else None
    secret = os.environ.get(LID_SECRET_FILE_ENV)
    lid = LidCache(root, record=record, secret_file=secret, ledger=ledger)
    vendor = VendorCassette(root, record=record, ledger=ledger, secret_file=secret)
    overrides = dict(item.split('=', 1) for item in args.set)
    from testing.pipeline_lab.cassette.format import audio_sha256

    cassettes = _cassette_index(root)
    segments, outcomes, without_words = [], {}, 0
    per_conversation: dict[str, dict] = {}
    stopped: dict[str, int] = {}
    for name, files in _conversations(args.units):
        units = []
        for path in files:
            with wave.open(str(path), 'rb') as source:
                if (source.getnchannels(), source.getsampwidth(), source.getframerate()) != (1, 2, 16000):
                    raise SystemExit(f'{path.name}: need 16 kHz mono PCM16')
                pcm = source.readframes(source.getnframes())
            words = cassettes.get(audio_sha256(pcm), ())
            without_words += not words
            units.append(CustodyUnit(pcm, words))
        conversation = 'c' + hashlib.sha256(name.encode()).hexdigest()[:12]
        try:
            result = replay_custody(
                units,
                lid=lid,
                vendor=vendor,
                conversation_id=conversation,
                input_language=args.input_language,
                language_source=args.language_source,
                self_lid=SelfLidCache(root, record=False) if args.language_source == 'record' else None,
                overrides=overrides,
            )
        except VendorMiss as miss:
            # The conversation stops at the unit that missed (no unrecorded or uncapped vendor call); the
            # others still run, so one Soniox fallback does not hide the rest of the day.
            reason = str(miss).split(' for request')[0]
            stopped[reason] = stopped.get(reason, 0) + 1
            continue
        per_conversation[name] = {
            **invented_report(result.segments),
            **{f'ok_words.{k}': v for k, v in _real_words(result.segments).items()},
        }
        segments += result.segments
        for unit in result.units:
            key = f"{unit.get('worker', '-')}|{unit.get('recovery', '-')}|{unit.get('outcome')}"
            outcomes[key] = outcomes.get(key, 0) + 1
    report = {
        'invented': invented_report(segments),
        'real_words': _real_words(segments),
        'unit_outcomes': dict(sorted(outcomes.items())),
        'units_without_worker_words': without_words,
        'stopped': stopped,
        'vendor_recorded': sum(1 for row in vendor.served if row['source'] == 'recorded') + lid.calls,
        'ledger': ledger.snapshot() if ledger is not None else None,
    }
    text = json.dumps(report, indent=2, sort_keys=True)
    print(text)
    if args.out is not None:
        from testing.pipeline_lab.store import private_write_text

        private_write_text(
            args.out, json.dumps({**report, 'per_conversation': per_conversation}, sort_keys=True) + '\n'
        )
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
