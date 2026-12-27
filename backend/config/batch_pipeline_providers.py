"""Worker-only provider selection; no serving path is enabled by these settings."""

from config.refactor_switches import default_off as rollout_default_off
from config.refactor_switches import default_on as rollout_default_on

import os
import math
import time
from dataclasses import dataclass


@dataclass(frozen=True)
class ProviderConfig:
    pool_kind: str = 'dedicated_batch'
    max_unit_seconds: float = 7200
    words: str = 'parakeet'
    diarizer: str = 'pyannote'
    batch_size: int = 8
    max_padded_seconds: float = 272
    window_seconds: float = 30
    context_seconds: float = 2
    reuse_live: bool = False
    # Left context from the same owner's contiguous predecessor for a unit whose
    # speech starts at sample 0 (TDT start-state empties). 0 disables; off until
    # the L4 community-1 replay qualifies it.
    asr_left_context_seconds: float = 0.0
    asr_left_context_units: int = 64
    # Batch pyannote segmentation/embeddings across the items of one locked
    # flight. Per-forward model batches keep the pinned batch size, so peak
    # VRAM does not grow; the audio-seconds budget bounds host-side features.
    # Off until the L4 paired run on the production checkpoint passes
    # (diarizer/batch_pipeline_flight_qualify.py).
    flight_batching: bool = False
    flight_batch_seconds: float = 1800
    # Serial chain: one WeSpeaker trunk forward per chunk of one unit, pooled
    # per local speaker, instead of one per (chunk, speaker) pair. Never packs
    # across units. Kill switch; the flight path always shares the trunk.
    shared_embedding_trunk: bool = True
    # Serial chain: a full-unit diarization takes the raw segmentation scores
    # its own VAD pass computed instead of a second forward. Kill switch.
    vad_segmentation_reuse: bool = True
    # A waiting lane prepares every leading unit of its flight that fits the
    # shared decode budget, not only the first. Kill switch.
    prepare_flight: bool = True
    # CUDA graph TDT label-looping decoding: same greedy algorithm and words as
    # eager; the chosen mode is asserted around every transcription. Kill switch.
    asr_cuda_graphs: bool = True
    # Dev-L4 Bench A kernel fast path (SCA-5987): reserve the TDT CUDA graph at
    # 8 rows x 900 steps on first capture, TF32 for the WeSpeaker trunk only, and
    # the two-anchor single-speaker clustering bypass. 244/244 identical words
    # and speaker counts on the replay. Kill switch; false restores all three.
    kernel_fastpath: bool = True
    # Per-owner Parakeet phrase boosting (NeMo per-stream GPU biasing, alpha 0.8,
    # 128-tree GPU LRU). Reserves ~145 MiB before the first graph capture; until
    # callers pass vocabularies every window decodes unboosted. Off restores the
    # plain decoder. Ramp plan: config/feature-flags.yaml.
    parakeet_phrase_boosting: bool = False

    def __post_init__(self):
        if self.pool_kind != 'dedicated_batch':
            raise ValueError('unknown GPU pool kind')
        if not math.isfinite(self.max_unit_seconds) or not 0 < self.max_unit_seconds <= 7200:
            raise ValueError('unit exceeds pool duration limit')
        if not self.words or not self.diarizer:
            raise ValueError('provider names must be nonempty')
        if not 1 <= self.batch_size <= 32:
            raise ValueError('batch size must be in [1, 32]')
        values = (self.max_padded_seconds, self.window_seconds, self.context_seconds)
        if not all(math.isfinite(v) for v in values):
            raise ValueError('window limits must be finite')
        if not 0 < self.window_seconds <= 120 or not 0 <= self.context_seconds < self.window_seconds / 2:
            raise ValueError('invalid ASR window/context')
        if self.max_padded_seconds < self.window_seconds + 2 * self.context_seconds:
            raise ValueError('padded budget must fit one context window')
        if not math.isfinite(self.asr_left_context_seconds) or not 0 <= self.asr_left_context_seconds <= 30:
            raise ValueError('ASR left context must be in [0, 30] seconds')
        if not 0 <= self.asr_left_context_units <= 1024:
            raise ValueError('ASR left context cache must hold [0, 1024] units')
        if not math.isfinite(self.flight_batch_seconds) or not 0 < self.flight_batch_seconds <= 7200:
            raise ValueError('flight batch budget must be in (0, 7200] audio seconds')


def phrase_canary_expired() -> bool:
    """A fixed Release timestamp follows the canary through process and pod restarts."""
    start = os.getenv('BATCH_PIPELINE_PHRASE_CANARY_STARTED_AT')
    if start is None:
        return False
    return not (len(start) == 10 and start.isascii() and start.isdigit() and 0 <= time.time() - int(start) < 14400)


def provider_config() -> ProviderConfig:
    pool_kind = os.getenv('BATCH_PIPELINE_POOL_KIND', 'dedicated_batch')
    return ProviderConfig(
        pool_kind=pool_kind,
        max_unit_seconds=float(os.getenv('BATCH_PIPELINE_UNIT_SECONDS', '7200')),
        words=os.getenv('BATCH_PIPELINE_WORDS_PROVIDER', 'parakeet'),
        diarizer=os.getenv('BATCH_PIPELINE_DIARIZER', 'pyannote'),
        batch_size=int(os.getenv('BATCH_PIPELINE_MODEL_BATCH_SIZE', '8')),
        max_padded_seconds=float(os.getenv('BATCH_PIPELINE_PADDED_SECONDS', '272')),
        window_seconds=float(os.getenv('BATCH_PIPELINE_WINDOW_SECONDS', '30')),
        context_seconds=float(os.getenv('BATCH_PIPELINE_CONTEXT_SECONDS', '2')),
        reuse_live=rollout_default_off(
            'BATCH_PIPELINE_REUSE_LIVE_ENABLED',
            os.getenv('BATCH_PIPELINE_REUSE_LIVE_ENABLED', 'false').lower() == 'true',
        ),
        # Off by default; set seconds (e.g. 8) to enable on a qualified pool.
        asr_left_context_seconds=float(os.getenv('BATCH_PIPELINE_ASR_LEFT_CONTEXT_SECONDS', '0')),
        asr_left_context_units=int(os.getenv('BATCH_PIPELINE_ASR_LEFT_CONTEXT_UNITS', '64')),
        # Dark until qualified: only an explicit 'true' enables packing.
        flight_batching=rollout_default_off(
            'BATCH_PIPELINE_FLIGHT_BATCHING_ENABLED',
            os.getenv('BATCH_PIPELINE_FLIGHT_BATCHING_ENABLED', 'false').strip().lower() == 'true',
        ),
        flight_batch_seconds=float(os.getenv('BATCH_PIPELINE_FLIGHT_BATCH_SECONDS', '1800')),
        # Ship-on: only an explicit 'false' restores the per-pair forward.
        shared_embedding_trunk=rollout_default_on(
            'BATCH_PIPELINE_SHARED_EMBEDDING_TRUNK_ENABLED',
            os.getenv('BATCH_PIPELINE_SHARED_EMBEDDING_TRUNK_ENABLED', 'true').strip().lower() != 'false',
        ),
        # Ship-on: only an explicit 'false' restores the second segmentation forward.
        vad_segmentation_reuse=rollout_default_on(
            'BATCH_PIPELINE_VAD_SEGMENTATION_REUSE_ENABLED',
            os.getenv('BATCH_PIPELINE_VAD_SEGMENTATION_REUSE_ENABLED', 'true').strip().lower() != 'false',
        ),
        # Ship-on: only an explicit 'false' restores first-decode-only preparation.
        prepare_flight=rollout_default_on(
            'BATCH_PIPELINE_PREPARE_FLIGHT_ENABLED',
            os.getenv('BATCH_PIPELINE_PREPARE_FLIGHT_ENABLED', 'true').strip().lower() != 'false',
        ),
        # Ship-on: only an explicit 'false' restores asserted eager decoding.
        asr_cuda_graphs=rollout_default_on(
            'BATCH_PIPELINE_ASR_CUDA_GRAPHS_ENABLED',
            os.getenv('BATCH_PIPELINE_ASR_CUDA_GRAPHS_ENABLED', 'true').strip().lower() != 'false',
        ),
        # Ship-on: only an explicit 'false' restores stock decoder capture, FP32 embedding and VBx on every unit.
        kernel_fastpath=rollout_default_on(
            'BATCH_PIPELINE_KERNEL_FASTPATH_ENABLED',
            os.getenv('BATCH_PIPELINE_KERNEL_FASTPATH_ENABLED', 'true').strip().lower() != 'false',
        ),
        # Dark until vocabularies flow and a canary qualifies it: only an explicit 'true' enables it.
        parakeet_phrase_boosting=not phrase_canary_expired()
        and rollout_default_off(
            'BATCH_PIPELINE_PARAKEET_PHRASE_BOOSTING_ENABLED',
            os.getenv('BATCH_PIPELINE_PARAKEET_PHRASE_BOOSTING_ENABLED', 'false').strip().lower() == 'true',
        ),
    )
