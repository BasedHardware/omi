"""New audio behind catch-up audio: how long a just-recorded upload waits for a GPU worker.

Production files almost every just-recorded phone upload in the ``backfill`` sync lane, so it is queued as
RECENT together with every owner's catch-up audio. This fixture reproduces that on the real admission,
scheduler and pump: ``catching_up_owners`` each hold a stock of day-old uploads, ``talking_owners`` keep
uploading audio that is one or two minutes old, and the worker fleet is smaller than the two together.

``compare`` runs the same seeded workload with experiment ``fresh_class_for_new_audio`` off and on. The
measure is admission to the first time a worker takes the unit. Absolute seconds depend on the fleet model;
the comparison between the arms is what the test pins. The whole-fleet gate does not apply: the catch-up
stock is meant to outlast the run.
"""

from __future__ import annotations

from typing import Any

from testing.pipeline_sim.scorer import percentile
from testing.pipeline_sim.sim import SimConfig, SimResult, simulate
from testing.pipeline_sim.stt import STTProfile
from testing.pipeline_sim.workload import BURST, NORMAL, WorkloadSpec

EXPERIMENT = 'fresh_class_for_new_audio'


def config(
    seed: int = 1,
    *,
    promoted: bool = False,
    talking_owners: int = 30,
    uploads_per_talking_owner_per_hour: float = 16.0,
    catching_up_owners: int = 60,
    uploads_per_catching_up_owner: int = 40,
    gpu_seconds_per_unit: float = 4.0,
    pause_units: int | None = None,
    horizon_seconds: float = 3600.0,
) -> SimConfig:
    """One arm. The default fleet takes about 15 units a minute; new audio alone needs about 8."""
    extra = {} if pause_units is None else {'fresh_class_pause_units': pause_units}
    return SimConfig(
        name='new_audio_wait',
        seed=seed,
        workload=WorkloadSpec(
            owners=talking_owners + catching_up_owners,
            uploads_per_owner_per_hour=uploads_per_talking_owner_per_hour,
            arrival_seconds=horizon_seconds,
            segments_per_upload=(1, 1),
            speech_seconds=(8.0, 25.0),
            near_silence_fraction=0.0,
            silence_fraction=0.0,
            # As production files a phone's just-recorded upload: lane backfill, a minute or two old.
            lane='backfill',
            recording_age_seconds=(20.0, 180.0),
            burst_owners=catching_up_owners,
            burst_uploads=uploads_per_catching_up_owner,
            burst_at=1.0,
            burst_segment_seconds=(15.0, 28.0),
        ),
        # Recognition itself is not the limit here; the worker's time per unit is.
        stt=STTProfile(min_replicas=4, max_replicas=4),
        gpu_pumps=1,
        gpu_seconds_per_item=gpu_seconds_per_unit,
        horizon_seconds=horizon_seconds,
        gate_poll_seconds=10**9,  # No whole-fleet verdict: the catch-up stock outlasts the run by design.
        legacy_sync='dark',
        # Compare the original capped experiment on both arms of the rollback policy.
        flags={
            'BATCH_PIPELINE_FRESH_GPU_PRIORITY_ENABLED': 'false',
            'OMI_RELIABILITY_EXPERIMENTS': EXPERIMENT if promoted else '',
        },
        **extra,
    )


def _waits(result: SimResult, owner_kind: str, *, promoted: bool | None = None) -> list[float]:
    assert result.store is not None
    waits = []
    for record in result.records:
        if record.spec.owner_kind != owner_kind or record.accepted_at is None:
            continue
        for segment in record.segment_ids:
            if promoted is not None and ('admitted_priority' in result.store.rows['jobs', segment]) is not promoted:
                continue
            taken = result.first_worker_at.get(segment)
            # A unit no worker reached by the end of the run has waited at least until then.
            waits.append((taken if taken is not None else result.ended_at) - record.accepted_at)
    return waits


def _classes(result: SimResult, owner_kind: str) -> dict[str, int]:
    assert result.store is not None
    counts: dict[str, int] = {}
    for record in result.records:
        if record.spec.owner_kind != owner_kind:
            continue
        for segment in record.segment_ids:
            job = result.store.rows['jobs', segment]
            key = f"priority {job['priority']}, admitted {job.get('admitted_priority', job['priority'])}"
            counts[key] = counts.get(key, 0) + 1
    return counts


def summarize(result: SimResult) -> dict[str, Any]:
    new, old = _waits(result, NORMAL), _waits(result, BURST)
    reached = lambda kind: sum(  # noqa: E731
        segment in result.first_worker_at
        for record in result.records
        if record.spec.owner_kind == kind
        for segment in record.segment_ids
    )
    return {
        'new_units': len(new),
        'new_wait_p50_seconds': round(percentile(new, 0.5) or 0.0, 1),
        'new_wait_p90_seconds': round(percentile(new, 0.9) or 0.0, 1),
        'new_units_a_worker_reached': reached(NORMAL),
        'new_unit_classes': _classes(result, NORMAL),
        'catch_up_units': len(old),
        'catch_up_units_a_worker_reached': reached(BURST),
        'catch_up_wait_p50_seconds': round(percentile(old, 0.5) or 0.0, 1),
        'catch_up_unit_classes': _classes(result, BURST),
        'promoted_uploads': result.counters.get('fresh_class_promoted_uploads', 0),
        'promoted_wait_p90_seconds': round(percentile(_waits(result, NORMAL, promoted=True), 0.9) or 0.0, 1),
    }


def compare(seed: int = 1, **params: Any) -> dict[str, dict[str, Any]]:
    """The same workload with the experiment off and on."""
    return {
        'off': summarize(simulate(config(seed, promoted=False, **params))),
        'on': summarize(simulate(config(seed, promoted=True, **params))),
    }
