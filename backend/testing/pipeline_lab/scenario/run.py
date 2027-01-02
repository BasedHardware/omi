"""Run one scenario through the real v3 code on the local stack, in this process.

    python -m testing.pipeline_lab.scenario.run --file SCENARIO.json --out DIR

Normally started by ``python -m testing.pipeline_lab scenario run`` (``scenario/stack.py``), once per
scenario in a fresh process, with ``FIRESTORE_EMULATOR_HOST`` and ``OMI_PIPELINE_LAB_REDIS`` naming a
loopback emulator and Redis. Same lab environment as a day replay (``v3/run.py``): the virtual clock, the
loopback Cloud Tasks queue, capture-only sinks, the in-process vector index with the fake embedder, the
lab's scripted fake LLM gateway, and the production flag profile of this checkout
(``deploy/runtime_env.yaml``, service ``backend-sync``) with the scenario's ``env`` on top.

Writes ``DIR/result.json`` (outside git) and prints the same JSON as its last stdout line. Its ``ops`` block
holds the run's operation counts (``scenario/budget.py``): Firestore reads, writes, deletes and no-op writes
by collection, and vendor calls (fake gateway requests, fast-finish STT calls, cassette plays).

Isolation (set by the parent, ``scenario/stack.py``): ``OMI_PIPELINE_LAB_PROJECT_ID`` names this run's own
``demo-lab-<run id>`` Firestore project, ``OMI_PIPELINE_LAB_REDIS_DB`` the Redis database it leased, and
``OMI_PIPELINE_LAB_REDIS_LEASE`` the run id holding that lease; the reset clears only that database.
"""

from __future__ import annotations

import argparse
import asyncio
from contextlib import ExitStack
from dataclasses import replace
from datetime import datetime, timedelta
import importlib.util
import json
import os
from pathlib import Path
import sys
import time
import traceback
from typing import Any, Callable, Mapping, Optional, Sequence
from unittest.mock import patch

from testing.pipeline_lab.scenario import budget as budgets
from testing.pipeline_lab.scenario.checks import OUTCOMES, evaluate, outcome
from testing.pipeline_lab.scenario.home import HOME_MODULES, HomeRecorder, handle_of
from testing.pipeline_lab.scenario.spec import Scenario, load_scenario, plan_events, seed_plan
from testing.pipeline_lab.store import StoreRefused, private_dir, private_write_text

FAST_FINISH_ENV = 'CONVERSATIONS_V3_FAST_FINISH'
RUNTIME_ENV = Path(__file__).resolve().parents[3] / 'deploy' / 'runtime_env.yaml'
REDIS_LEASE_ENV = 'OMI_PIPELINE_LAB_REDIS_LEASE'


def product_runtime_env() -> Path:
    """``deploy/runtime_env.yaml`` of the product tree on ``sys.path`` (a compare arm's, not the lab's)."""
    spec = importlib.util.find_spec('database')
    if spec is not None and spec.origin:
        candidate = Path(spec.origin).resolve().parents[1] / 'deploy' / 'runtime_env.yaml'
        if candidate.exists():
            return candidate
    return RUNTIME_ENV


def scenario_overlay(
    scenario: Scenario, runtime_env: Path = RUNTIME_ENV, arm: Optional[Mapping[str, Any]] = None
) -> Any:
    """Production's backend-sync profile at this checkout, then fast finish per the scenario, then its env, then
    a ``scenario compare`` arm's overlay (``--arm-overlay``: its env, serving, gates and model_config win)."""
    from testing.pipeline_lab.stack.overlay import Overlay
    from testing.pipeline_lab.stack.runtime_env import overlay_from_runtime_env
    from testing.pipeline_lab.v3.run import lab_overlay

    payload, _ = overlay_from_runtime_env(runtime_env, environment='prod', service='backend-sync')
    env = dict(payload.get('env') or {})
    if scenario.finish is not None:
        env[FAST_FINISH_ENV] = 'on' if scenario.finish.fast_finish else 'off'
    env.update(scenario.env)
    payload = {**payload, 'env': env, 'name': f'scenario:{scenario.name}'}
    if arm:
        extra = Overlay.from_mapping(arm)
        payload['env'] = {**env, **extra.env}
        for key in ('serving', 'gates', 'model_config'):
            payload[key] = {**(payload.get(key) or {}), **getattr(extra, key)}
        payload['strict'] = bool(payload.get('strict')) or extra.strict
        payload['name'] = f'scenario:{scenario.name}+{extra.name or "arm"}'
    return lab_overlay(Overlay.from_mapping(payload))


def queue_models(scenario: Scenario) -> dict[str, Any]:
    """``LoopbackTasks`` arguments for the scenario's ``queues`` block; nothing without one (the unmodelled
    queue: no limit, no retries)."""
    from testing.pipeline_lab.v3.tasks import QueueModel

    if scenario.queues is None:
        return {}
    models = {name: QueueModel(**{k: v for k, v in limits.items()}) for name, limits in scenario.queues.limits.items()}
    models.update({name: QueueModel(missing=True) for name in scenario.queues.missing})
    return {'queues': models, 'default': QueueModel()}


def seed_account(client: Any, uid: str, scenario: Scenario) -> str:
    """The account document production always has (the reset removes it): sync on (or the scenario's
    ``account`` setting), through the product's own settings writer. The batch privacy fence refuses a
    missing account (``account_missing``)."""
    from database import users as users_db

    enabled = scenario.account.private_cloud_sync_enabled
    users_db.set_user_private_cloud_sync_enabled(uid, enabled)
    paired = scenario.account.first_pairing_seen_at
    if paired is not None:
        client.collection('users').document(uid).set({'first_pairing_seen_at': scenario.at(paired)}, merge=True)
    return 'private_cloud_sync_enabled' if enabled else 'private_cloud_sync_disabled'


SEED_WORDS = ('lantern', 'harbor', 'maple', 'pebble', 'orchard', 'canvas', 'meadow', 'copper', 'willow', 'saffron')


def seed_row(doc_id: str, kind: str, created: datetime) -> dict[str, Any]:
    """One synthetic Home-history row of a ``seed`` kind, in the shapes the v3 Home query meets."""
    words = 40 if kind == 'visible' else 4
    text = ' '.join(SEED_WORDS[i % len(SEED_WORDS)] for i in range(words)).capitalize() + '.'
    row: dict[str, Any] = {
        'id': doc_id,
        'created_at': created,
        'started_at': created,
        'finished_at': created + timedelta(seconds=30),
        'status': 'completed',
        'discarded': kind == 'discarded',
        'source': 'omi',
        'language': 'en',
        'structured': {'title': f'Seeded {kind}', 'overview': 'Synthetic seeded history.', 'category': 'other'},
        'transcript_segments': [
            {'id': f'{doc_id}-0', 'text': text, 'speaker': 'SPEAKER_00', 'speaker_id': 0, 'is_user': True,
             'start': 0.0, 'end': 30.0}
        ],
        'audio_files': [],
        'private_cloud_sync_enabled': True,
    }  # fmt: skip
    if kind == 'desktop_hollow':
        row.update(source='desktop', started_at=created - timedelta(minutes=10), finished_at=created)
        row['transcript_segments'] = [
            {
                **row['transcript_segments'][0],
                'id': f'{doc_id}-{at}',
                'text': 'violet triangles rotate',
                'start': at,
                'end': at + 1,
            }
            for at in (0, 300, 599)
        ]
        return row
    if kind == 'recording':
        row.update(recording=True, structured={})
        return row
    row.update(v3_derived=True, v3_recording_ids=[], tile_state='done', kind='conversation', home_hidden=False)
    row['home_hidden_reason'] = 'conversation'
    if kind == 'below_word_minimum':
        row.update(home_hidden=True, home_hidden_reason='below_word_minimum')
    elif kind == 'media':
        row.update(home_hidden=True, home_hidden_reason='media', kind='media')
    return row


def seed_history(firestore: Any, uid: str, scenario: Scenario) -> dict[str, Any]:
    """Write the scenario's ``seed`` rows before t0 through the product's stored-shape seam
    (``encode_conversation_for_write``, the same seam a day replay seeds history with), stamped with the
    Home candidate bit the product's writers set; 400 per batch. Returns counts and the seeded handles."""
    from database import conversations as conversations_db, home_visibility_index

    plan = seed_plan(scenario)
    collection = firestore.collection('users').document(uid).collection('conversations')
    batch, pending, kinds = firestore.batch(), 0, {}
    for doc_id, kind, minutes in plan:
        row = seed_row(doc_id, kind, scenario.t0 - timedelta(minutes=minutes))
        data = conversations_db.encode_conversation_for_write(uid, row, 'standard')
        batch.set(collection.document(doc_id), home_visibility_index.stamp(data))
        kinds[kind] = kinds.get(kind, 0) + 1
        pending += 1
        if pending >= 400:
            batch.commit()
            batch, pending = firestore.batch(), 0
    if pending:
        batch.commit()
    return {
        'rows': len(plan),
        'kinds': kinds,
        'visible': [handle_of(doc_id) for doc_id, kind, _ in plan if kind in ('visible', 'desktop_hollow')],
        'hidden': [handle_of(doc_id) for doc_id, kind, _ in plan if kind not in ('visible', 'desktop_hollow')],
        'desktop': [doc_id for doc_id, kind, _ in plan if kind == 'desktop_hollow'],
    }


def run_profile_refresh_at_trigger(stack: ExitStack) -> None:
    """Run the AI profile refresh where the product schedules it, on the calling thread.

    In production ``utils.ai_profile_refresh.schedule_refresh`` hands the refresh to a postprocess thread. Left
    detached here it races the rest of its event, and the race reaches the results the lab compares:

    - how many titled conversations it reads and validates (``users/<uid>/conversations`` and
      ``deleted_conversations`` reads differ between repeats: ``home_background_inside_long_stretch``,
      ``stage_queues_user_end_during_backlog``);
    - whether its fenced profile write lands. The outline context includes the profile text, so a landed
      write makes the next pass ask for the outline again (``outline_kept_across_passes``: 46 model calls with
      the write, 45 without).

    Running it at its trigger is one of the orders production can take, and the same one on every run. Budgets
    are measured with it; do not remove this without replacing it by another fixed order.
    """
    from utils import ai_profile_refresh

    def refresh_at_trigger(executor, refresh, *args, **kwargs):
        refresh(*args, **kwargs)

    stack.enter_context(patch.object(ai_profile_refresh, 'submit_with_context', refresh_at_trigger))


def install_memory_read_clock(stack: ExitStack, now: Callable[[], float]) -> None:
    """Refill the shared memory read allowance between scripted events.

    The product singleton captures time.monotonic at import. On a fast host two summaries
    minutes apart can then share one second's allowance and lose the second memory lookup.
    Keep the real burst and in-flight limits, and leave RPC deadlines on the host clock.
    """
    from utils.memory import read_resilience

    allowance = read_resilience.RetryAllowance(clock=now)
    stack.enter_context(patch.object(read_resilience, '_retry_allowance', allowance))


async def run_scenario(
    scenario: Scenario,
    out_dir: Path,
    *,
    llm_url: str,
    tick: bool = True,
    audio: Optional[dict] = None,
    trace_calls: bool = False,
    llm_requests: Optional[Any] = None,
    arm_overlay: Optional[Mapping[str, Any]] = None,
    speakers: Optional[Any] = None,
) -> dict[str, Any]:
    from testing.pipeline_lab.chain.barrier import ExecutorBarrier
    from testing.pipeline_lab.chain.driver import ProductChainStore, ProductFinalizer
    from testing.pipeline_lab.chain.export import live_items
    from testing.pipeline_lab.quality_metrics import card_facts, firestore_metrics, item_metrics, llm_metrics, summarize
    from testing.pipeline_lab.llm_proxy.tagging import CONVERSATION_HEADER, STAGE_HEADER, recording_ids
    from testing.pipeline_lab.chain.run import PRODUCT_MODULES, _record_processing_failures
    from testing.pipeline_lab.scenario.ops import SCENARIO_MODULES, ScenarioOps
    from testing.pipeline_lab.seed.writer import reset_lab_state
    from testing.pipeline_lab.sinks.capture import CaptureSinks
    from testing.pipeline_lab.stack.clock import LabClock, installed_clock
    from testing.pipeline_lab.stack.config import LabStackConfig
    from testing.pipeline_lab.stack.env import lab_environment
    from testing.pipeline_lab.stack.io import append_jsonl
    from testing.pipeline_lab.v3.driver import V3Driver
    from testing.pipeline_lab.v3.product import (
        V3_MODULES,
        admit,
        clear_admission,
        install_attribution,
    )
    from testing.pipeline_lab.v3.tasks import LoopbackTasks
    from testing.pipeline_lab.vector import install_vector_index
    from testing.pipeline_lab.vector.embed import FakeEmbedder, install_embeddings
    from testing.pipeline_lab.vector.index import NumericVectorIndex

    config = replace(LabStackConfig.from_env(), llm_proxy_url=llm_url, lab_root=out_dir / 'lab')
    if speakers is not None:  # the speaker peer (speakers/scenario.py) is one more loopback peer
        config = replace(config, extra_loopback_ports=(*config.extra_loopback_ports, *speakers.ports()))
    redis_lease = os.environ.get(REDIS_LEASE_ENV) or None  # read now: the lab environment clears os.environ
    trace_writes = os.environ.get(budgets.WRITE_SITES_ENV) == '1'
    events = plan_events(scenario)
    start = min(scenario.t0, events[0].instant) - timedelta(seconds=1)
    clock = LabClock(start, tick=tick)
    timings: dict[str, float] = {}
    mark = time.perf_counter()
    result: dict[str, Any] = {'scenario': scenario.name, 'timings': timings}
    if arm_overlay:
        result['arm_overlay'] = str(arm_overlay.get('name') or 'arm')
    embedder = FakeEmbedder(3072)
    index = NumericVectorIndex(dimension=embedder.dimension)
    with lab_environment(
        config,
        scenario_overlay(scenario, product_runtime_env(), arm_overlay),
        run_dir=out_dir,
        preimport=PRODUCT_MODULES + V3_MODULES + SCENARIO_MODULES + HOME_MODULES,
    ) as env, ExitStack() as stack:
        install_vector_index(stack, index)
        install_embeddings(stack, embedder)
        sinks = CaptureSinks(
            run_dir=out_dir, clock=clock.now, allowed_ports=config.loopback_ports(), proxy_url=config.llm_proxy_url
        ).install(stack)
        barrier = ExecutorBarrier()
        barrier.instrument_product(stack)
        run_profile_refresh_at_trigger(stack)
        if not tick:
            install_memory_read_clock(stack, clock.timestamp)
        _record_processing_failures(stack, out_dir / 'processing_errors.log')
        tasks = LoopbackTasks(
            clock.now, log=lambda row: append_jsonl(out_dir / 'v3_tasks.jsonl', row), **queue_models(scenario)
        )
        tasks.install(stack)
        install_attribution(stack)
        counter = budgets.install(stack, env.firestore, budgets.OpCounter(write_sites=trace_writes))
        stack.enter_context(installed_clock(clock))
        # --trace-calls (scenario/reach.py): files with a function called from here to the final snapshot.
        trace = None
        if trace_calls:
            from testing.pipeline_lab.scenario.reach import CallTrace

            trace = CallTrace().start()
        if speakers is not None:
            # The speaker peer's URLs, set after the overlay (its random port would make the overlay digest differ
            # between repeats), and the staged-unit reads answered from this run's batch lane (speakers/scenario.py).
            stack.enter_context(patch.dict(os.environ, speakers.env()))
            env.decisions.record('speaker_peer', speakers.mode, 'lab_peer')
            speakers.install(stack)
        if audio:  # audio_file recordings: their words through the lab's batch/sync lane code (scenario/audio.py)
            from testing.pipeline_lab.scenario.audio import materialize

            scenario, result['audio'] = materialize(scenario, audio, speakers=speakers)
        # Home (home.json): the product's own Home routes, called by ops before each checkpoint's snapshot
        # and here before the final one, inside this run's isolated emulator project and Redis database.
        home = HomeRecorder(uid=config.uid, out_dir=out_dir, offset=scenario.offset, now=clock.now)
        ops = ScenarioOps(
            scenario=scenario,
            firestore=env.firestore,
            finalizer=ProductFinalizer(env.firestore),
            barrier=barrier,
            home=home,
        )
        ops.install(stack)
        ops.tasks = tasks
        if speakers is not None and scenario.speakers is not None and scenario.speakers.truth is not None:
            from testing.pipeline_lab.speakers.scenario import SpeakerScoring

            ops.speaker_scoring = SpeakerScoring.for_scenario(scenario, audio or {})
            ops.speaker_scoring.final_pass = speakers.final_pass
        ops.stt_sources = {row['label']: row['source'] for row in (result.get('audio') or {}).get('recordings', [])}
        ops.stt_routes = {
            row['label']: row['route']
            for row in (result.get('audio') or {}).get('recordings', [])
            if isinstance(row.get('route'), dict)
        }
        clock.set(start)
        reset_lab_state(env.firestore, env.redis, config.uid, redis_lease=redis_lease)
        result['account'] = seed_account(env.firestore, config.uid, scenario)
        if speakers is not None:  # the enrolled gallery, through product writers (not counted)
            speakers.seed_gallery(config.uid, clock.now())
        seeded = seed_history(env.firestore, config.uid, scenario) if scenario.seed else None
        if seeded is not None:
            ops.seeded = {handle for handle in seeded['visible'] + seeded['hidden']}
            result['seed'] = {'rows': seeded['rows'], 'kinds': seeded['kinds']}
        timings['environment'] = round(time.perf_counter() - mark, 3)
        mark = time.perf_counter()
        try:
            admission = admit(config.uid)
            if not admission['admitted']:
                raise RuntimeError('the lab uid is not admitted to conversations v3 under this overlay')
            horizon = max(e.instant for e in events) + (scenario.at(scenario.tail_seconds) - scenario.t0)
            clock.set(start)  # setup took real time on a ticking clock
            queues = scenario.queues
            for filler in queues.filler if queues is not None else ():
                tasks.fill(filler.queue, scenario.at(filler.at).timestamp(), filler.tasks, filler.seconds)
            driver = V3Driver(
                uid=config.uid,
                ops=ops,
                tasks=tasks,
                clock=clock,
                horizon=horizon,
                sweeps=True,
                **(
                    {
                        'task_seconds': queues.task_seconds,
                        'model_call_seconds': queues.llm_call_seconds,
                        'model_calls': (lambda: len(llm_requests())) if llm_requests is not None else None,
                    }
                    if queues is not None
                    else {}
                ),
            )
            llm_before = len(llm_requests()) if llm_requests is not None else 0
            counter.start()
            report = await driver.run(events)  # type: ignore[arg-type] - scenario events quack like arrivals
            timings['driver'] = round(time.perf_counter() - mark, 3)
            await asyncio.to_thread(ops.home_snapshot, None)  # before the final snapshot reads on_home
            quality_rows: list = []
            final = ops.snapshot(config.uid, quality_rows=quality_rows)
            recordings = ops.recordings(config.uid)
            paging = None
            if any(check.home_paging for check in scenario.checks):
                mark = time.perf_counter()
                visible = (seeded or {}).get('visible', []) + [row['handle'] for row in final if row['visible']]
                hidden = (seeded or {}).get('hidden', []) + [
                    row['handle'] for row in final if not row['visible'] and not row.get('deleted')
                ]

                def page() -> dict[str, Any]:
                    with budgets.scope('home'):
                        return home.page_to_end(visible, hidden)

                paging = await asyncio.to_thread(page)
                timings['paging'] = round(time.perf_counter() - mark, 3)
            counter.stop()
            llm_rows = (llm_requests() if llm_requests is not None else [])[llm_before:]
            llm_paths = [row.get('path', '') for row in llm_rows]
            final_by_handle = {row['handle']: row for row in final}
            measured = []
            day_actions = []
            day_memories = []
            shown = []
            store = ProductChainStore()
            for cid in (seeded or {}).get('desktop', []):
                from database.conversations import is_visible_conversation

                if row := store.read_conversation(config.uid, cid):
                    handle = handle_of(cid)
                    annotation = {
                        'handle': handle,
                        'visible': is_visible_conversation(row, hide_home=True, presentation=True),
                    }
                    final_by_handle[handle] = home.annotate_rows([annotation])[0]
                    quality_rows.append((handle, row))
            for handle, row in quality_rows:
                if row.get('deleted'):
                    continue
                cid = str(row['id'])
                annotated = final_by_handle[handle]
                on_home = annotated.get('on_home')
                visible = annotated['visible'] if on_home is None else on_home
                actions = (
                    store.action_items_for(config.uid, cid) or (row.get('structured') or {}).get('action_items') or []
                )
                actions = live_items(actions)
                memories = live_items(store.memories_for(config.uid, cid))
                day_actions.extend(actions)
                day_memories.extend(memories)
                measured.append(card_facts(row, shown=visible, memories=len(memories), actions=len(actions)))
                if visible:
                    shown.append({'id': cid, 'recordings': row.get('v3_recording_ids') or []})
            calls = []
            for index, request in enumerate(llm_rows):
                headers = request.get('headers') or {}
                calls.append(
                    {
                        'id': str(index),
                        'stage': headers.get(STAGE_HEADER.lower()),
                        'conversation_id': headers.get(CONVERSATION_HEADER.lower()),
                        'feature': headers.get('x-omi-llm-feature'),
                        'recording_ids': recording_ids(headers),
                        'tokens_in': request.get('tokens_in', 0),
                        'tokens_out': request.get('tokens_out', 0),
                        **(
                            {'upstream_ms': queues.llm_call_seconds * 1000, 'ttft_ms': queues.llm_call_seconds * 1000}
                            if queues
                            else {}
                        ),
                    }
                )
            quality = {**summarize(measured), **item_metrics(day_actions, day_memories), **llm_metrics(calls, shown)}
        finally:
            clear_admission(config.uid)
            if trace is not None:
                from testing.pipeline_lab.scenario.reach import CALLED_FILE

                private_write_text(out_dir / CALLED_FILE, json.dumps(trace.stop(), indent=0) + '\n')
    counts = counter.summary()
    counts['vendor_calls'] = budgets.vendor_counts(
        transcribe_calls=ops.transcribe_calls,
        cassette_plays=len((result.get('audio') or {}).get('recordings') or []),
        llm_paths=llm_paths,
    )
    quality.update(firestore_metrics(counts))
    facts = {
        **ops.facts(),
        'ops': counts,
        'paging': paging,
        'quality': quality,
        'claims': {r['label']: r['claims'] for r in recordings},
    }
    results = []
    for index_, check in enumerate(scenario.checks):
        if check.at is not None:
            seen = ops.checkpoints.get(index_)
            results.append(seen['result'] if seen else evaluate(check, [], ops.finish_label, facts))
        else:
            results.append(evaluate(check, final, ops.finish_label, facts))
    errors = [e for e in report.events if e.outcome == 'error']
    result.update(
        outcome=outcome(
            scenario,
            results,
            error='event errors' if errors else ('home route failed' if home.failures() else None),
        ),
        finish_target=ops.finish_label,
        checks=[r.as_dict() for r in results],
        expected_failure=scenario.expected_failure,
        timeline=[
            {
                't': scenario.offset(_parse(e.at)),
                'kind': e.detail.get('instant_source') if e.kind == 'arrival' else e.kind,
                'ref': _short_ref(e.ref),
                'outcome': e.outcome,
                **({'error': e.error, 'where': e.detail.get('where')} if e.error else {}),
                **{k: v for k, v in e.detail.items() if k not in ('where', 'instant_source', 'left_running')},
            }
            for e in report.events
        ],
        conversations=final,
        quality=quality,
        checkpoints={
            str(i): {'t': scenario.checks[i].at, 'conversations': seen['snapshot'], 'facts': seen.get('facts')}
            for i, seen in sorted(ops.checkpoints.items())
        },
        recordings=recordings,
        fast_finish=ops.fast_finish_outcomes,
        finish_taps=ops.finish_taps,
        ops=counts,
        budget=scenario.budget or None,
        paging={k: v for k, v in paging.items() if k != 'requests'} if paging else None,
        stand_ins=ops.stand_ins,
        stand_in_sources=ops.stand_in_sources,
        home=home.summary(),
        queues=tasks.stats(),
        # Requests to the fake gateway by the model name they carried (a lane name; counts only).
        llm_models=_count_by(str(row.get('model') or '') for row in llm_rows),
        driver=report.summary(),
        warnings=report.warnings,
        notifications=len(sinks.notifications),
        network_refusals=len(env.network.refusals),
    )
    from testing.pipeline_lab.scenario.standins import audio_steps, stand_in_notes

    if speakers is not None:
        result['speakers'] = speakers.summary()
    result.update(stand_in_notes=stand_in_notes(result), audio_steps=audio_steps(result))
    return result


def _count_by(names: Any) -> dict[str, int]:
    counts: dict[str, int] = {}
    for name in names:
        counts[name] = counts.get(name, 0) + 1
    return dict(sorted(counts.items()))


def _parse(at: str) -> datetime:
    return datetime.fromisoformat(at)


def _short_ref(ref: str) -> str:
    # Task names carry a hash of the lab uid and a minute; the minute is enough to read the timeline.
    for stage in ('summary', 'memory'):  # a split stage's own task (utils/conversations/v3/triggers.py)
        if ref.startswith(f'conversations-v3-{stage}-'):
            return stage
    return 'reconcile' if ref.startswith('conversations-v3-') else ref


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog='python -m testing.pipeline_lab.scenario.run')
    parser.add_argument('--file', required=True)
    parser.add_argument('--out', required=True, help='output directory (outside git)')
    parser.add_argument('--clock', choices=('frozen', 'tick'), default='frozen')
    parser.add_argument('--stt', choices=('replay', 'record-vendor', 'record-local'), default='replay')
    parser.add_argument('--stt-budget-usd', type=float, default=None)
    parser.add_argument('--windows', choices=('vad', 'fixed'), default='vad', help='record-local: how audio is cut')
    parser.add_argument(
        '--speakers', choices=('replay', 'record-local'), default='replay', help='speaker peer cassette mode'
    )
    parser.add_argument('--trace-calls', action='store_true', help='write called_files.json (scenario/reach.py)')
    parser.add_argument(
        '--arm-overlay', help='a `scenario compare` arm: lab overlay JSON applied on top of the scenario env'
    )
    args = parser.parse_args(argv)
    host = os.environ.get('FIRESTORE_EMULATOR_HOST', '')
    if not host.startswith(('127.0.0.1:', 'localhost:')):
        print(json.dumps({'outcome': 'error', 'error': 'FIRESTORE_EMULATOR_HOST must name a loopback emulator'}))
        return OUTCOMES['error']
    # Every file this process and its children create (the product's local storage blobs, a local STT worker's
    # files, anything the overlay's code writes) is owner-only, not only the files the lab writes itself.
    os.umask(0o077)
    try:
        out = private_dir(Path(args.out), '--out')
    except StoreRefused as refused:
        print(json.dumps({'outcome': 'error', 'error': str(refused)}))
        return OUTCOMES['error']
    started = time.perf_counter()
    from testing.pipeline_lab.scenario.paths import private_lab_root
    from testing.pipeline_lab.store import private_tempdir

    try:
        # The product's own temp files (sync and batch lanes on owner audio) go inside the private lab root.
        with private_tempdir(private_lab_root()):
            return _run_main(args, out, started)
    except StoreRefused as refused:
        print(json.dumps({'outcome': 'error', 'error': str(refused)}))
        return OUTCOMES['error']


def _run_main(args: argparse.Namespace, out: Path, started: float) -> int:
    from testing.pipeline_lab.scenario.audio import AudioError, prepare

    try:
        scenario = load_scenario(args.file)
        arm_overlay = json.loads(Path(args.arm_overlay).read_text()) if args.arm_overlay else None
        # Before the lab environment: recording on a miss may need the ambient env and network.
        # The env the product runs under (production profile, scenario env, arm env): stt routing decides with it.
        env = dict(scenario_overlay(scenario, product_runtime_env(), arm_overlay).env)
        audio = prepare(scenario, mode=args.stt, budget_usd=args.stt_budget_usd, windows=args.windows, env=env)
        from testing.pipeline_lab.llm_proxy.fake_upstream import FakeUpstream

        speakers = None
        if scenario.speakers is not None:  # before the lab env: the peer's cassette root needs the ambient env
            from testing.pipeline_lab.speakers.scenario import ScenarioSpeakers

            files = tuple(rec.audio_file for rec in scenario.audio_recordings)
            speakers = ScenarioSpeakers.start(scenario.speakers, args.speakers, audio_files=files)
        failures = [{'model': rule.model, 'times': rule.times, 'status': rule.status} for rule in scenario.llm_failures]
        upstream = FakeUpstream(**({'failures': failures} if failures else {})).start()
        try:
            result = asyncio.run(
                run_scenario(
                    scenario,
                    out,
                    llm_url=upstream.url,
                    tick=args.clock == 'tick',
                    audio=audio,
                    trace_calls=args.trace_calls,
                    llm_requests=lambda: list(upstream.requests),
                    arm_overlay=arm_overlay,
                    speakers=speakers,
                )
            )
            if failures:
                result['llm_failures'] = upstream.failures_served()
        finally:
            upstream.stop()
            if speakers is not None:
                speakers.stop()
    except AudioError as error:
        result = {'scenario': Path(args.file).stem, 'outcome': 'error', 'error': str(error)}
    except Exception as error:  # noqa: BLE001 - reported as the scenario's error outcome
        private_write_text(out / 'scenario_error.log', traceback.format_exc())
        result = {'outcome': 'error', 'error': type(error).__name__, 'log': str(out / 'scenario_error.log')}
    result['seconds'] = round(time.perf_counter() - started, 3)
    private_write_text(out / 'result.json', json.dumps(result, indent=1, default=str))
    print(json.dumps(result, default=str))
    return OUTCOMES.get(result.get('outcome', 'error'), 2)


if __name__ == '__main__':
    sys.exit(main())
