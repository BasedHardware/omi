"""Release-only stop controller. Never opens admission or expands the experiment.

Run as python -m scripts.phrase_boost_canary from backend/. See the runbook
for the reserved slot, distinct full-pool decision and independent backstop.
"""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
import signal
import subprocess
import sys
import time
from typing import Any, Callable

from scripts.diff_prod_adapter import CANARY_TARGETS
from scripts.integration_canary_metrics import Refused, require
from scripts.phrase_boost_gate import CAP, decision, server
from scripts.phrase_boost_reader import FLAG, INSTANCE, MAIN, NS, PB, START, Request, incarnation

CONTEXT = 'gke_based-hardware_us-central1_prod-omi-gke'
# No live transport until workload identity, route and isolated phase credentials are approved.
private_read: Callable[[Request], Counter[str]] | None = None
RULE = 'batch_parakeet_phrase_boost'


def run(*args, timeout=15):
    # Never print a manifest, flag document, raw probe or subprocess exception.
    return subprocess.run(args, check=True, capture_output=True, text=True, timeout=timeout).stdout


def kubectl(*args, timeout=15):
    return run('kubectl', '--context', CONTEXT, '-n', NS, *args, timeout=timeout)


def rule(*args):
    return run(sys.executable, 'scripts/omi_flags.py', *args)


def active_rule() -> dict[str, Any]:
    return json.loads(rule('show', RULE)) or {'active': False}


def pods(instance):
    return json.loads(kubectl('get', 'pods', '-l', f'{INSTANCE}={instance}', '-o', 'json'))['items']


def deployment(name):
    return json.loads(kubectl('get', 'deployment', name, '-o', 'json'))['spec']


def scale_plan(spec, reserve):
    """Only the three qualified primary metrics. Reversible even when HPA status changes."""
    require(spec['scaleTargetRef']['name'] == MAIN, 'wrong_hpa')
    expected = (3, 12) if reserve else (2, 11)
    require((spec['minReplicas'], spec['maxReplicas']) == expected, 'wrong_bounds')
    require(len(spec['metrics']) == len(CANARY_TARGETS), 'wrong_metrics')
    for metric, (original, target) in zip(spec['metrics'], CANARY_TARGETS):
        external = metric['external']
        name = original['name']['as']
        require(external['metric']['name'] == (name if reserve else name + '_minus_one'), 'wrong_metric')
        require(external['target']['type'] == 'AverageValue', 'wrong_target_type')
        value = external['target']['averageValue']
        milli = int(value[:-1]) if value.endswith('m') else float(value) * 1000
        require(milli == target, 'wrong_target')
        external['metric']['name'] = name + '_minus_one' if reserve else name
    delta = -1 if reserve else 1
    spec['minReplicas'] += delta
    spec['maxReplicas'] += delta
    return spec


def hpa():
    return json.loads(kubectl('get', 'hpa', MAIN, '-o', 'json'))


def exchange(reserve):
    require(not pods(PB) and deployment(PB)['replicas'] == 0, 'slot_still_occupied')
    original = hpa()
    spec = original['spec']
    if not reserve and spec['maxReplicas'] == 12:
        scale_plan(spec, True)  # Already restored. Validate before accepting a retry.
        return
    patch = {
        'metadata': {'resourceVersion': original['metadata']['resourceVersion']},
        'spec': scale_plan(spec, reserve),
    }
    kubectl('patch', 'hpa', MAIN, '--type=merge', '-p', json.dumps(patch))


def settings(spec, boosted, start):
    (container,) = [c for c in spec['containers'] if c['name'] == 'worker']
    env = {entry['name']: entry for entry in container['env']}
    require(len(env) == len(container['env']), 'duplicate_env')
    require(env.pop(FLAG, {'value': 'false'}).get('value') == str(boosted).lower(), 'wrong_flag')
    if boosted:
        require(env.pop(START)['value'] == str(start), 'wrong_cutoff')
    require(env['BATCH_PIPELINE_CORRECTNESS_METRICS_ENABLED']['value'] == 'true', 'empty_asr_disabled')
    require('@sha256:' in container['image'], 'unpinned_image')
    return container['image'], spec['nodeSelector'], container['resources'], env


def scrape(pod: dict[str, Any], boosted: bool, *, phase: str = 'qualify', start: int | None = None) -> Counter[str]:
    if private_read is None:
        raise Refused('private_reader_disabled')
    return private_read(Request(phase, incarnation(pod), boosted, start))


def ready(pod):
    return not pod['metadata'].get('deletionTimestamp') and any(
        c['type'] == 'Ready' and c['status'] == 'True' for c in pod['status']['conditions']
    )


def snapshot(start):
    controls, trial = pods(MAIN), pods(PB)
    scaler = hpa()
    readings = {m['external']['metric']['name'] for m in scaler['status']['currentMetrics'] if 'external' in m}
    require(readings == {r['name']['as'] + '_minus_one' for r, _ in CANARY_TARGETS}, 'missing_hpa_reading')
    scale_plan(scaler['spec'], False)
    require(len(trial) <= 1 and len(controls) <= 11, 'replica_overrun')
    main, canary = deployment(MAIN), deployment(PB)
    reference = settings(main['template']['spec'], False, start)
    require(settings(canary['template']['spec'], True, start) == reference, 'template_drift')
    for spec in (main, canary):
        require(spec['strategy']['rollingUpdate']['maxSurge'] == 0, 'surge')
    require(canary['replicas'] <= 1, 'canary_count')
    if not trial:
        require(len(controls) == main['replicas'] and all(map(ready, controls)), 'controls_not_settled')
    for pod in controls + trial:
        require(settings(pod['spec'], pod in trial, start) == reference, 'pod_drift')
    live = [p for p in controls + trial if ready(p)]
    require(any(p in controls for p in live), 'no_controls')
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda p: scrape(p, p in trial, phase='watch', start=start), live))
    return {incarnation(p): (p in trial, result) for p, result in zip(live, results)}


def admission_time(ready_at):
    state = active_rule()
    if not state['active'] or not (state.get('rollout_percentage', 0) > 0 or state.get('allow_uids')):
        return None
    # The flag writer records the UTC update in the same transaction as the rule.
    opened = datetime.fromisoformat(state['updated_at'])
    require(opened.tzinfo is not None and ready_at <= opened.timestamp() <= time.time(), 'invalid_admission_time')
    return opened.timestamp()


def observe(start):
    initial = True
    previous = {}
    canary, control = Counter(), Counter()
    trial_id = None
    measured_from = None
    ready_at = None
    while True:
        elapsed = int(time.time()) - start
        if elapsed >= CAP:
            return 'cutoff'
        require(elapsed >= 0, 'future_clock')
        rows = snapshot(start)
        ids = [uid for uid, (trial, _) in rows.items() if trial]
        if ready_at is None:
            require(not active_rule()['active'], 'premature_admission')
            if ids:
                (trial_id,) = ids
                ready_at = time.time()
                print('READY one canary and verified controls. Release owns admission.', flush=True)
            elif elapsed >= 900:
                return 'missing_canary'
            elif initial:
                print('ARMED waiting for one replica in the drained slot', flush=True)
                initial = False
        else:
            require(ids == [trial_id], 'canary_replaced')
            if measured_from is None:
                measured_from = admission_time(ready_at)
                if measured_from is None and elapsed >= 900:
                    return 'missing_admission'
        if measured_from is not None:
            # Keep completed intervals even after scale-in. A new or returning
            # worker incarnation establishes its own baseline without importing earlier work.
            for uid, (trial, counters) in rows.items():
                if uid not in previous:
                    continue
                delta = counters.copy()
                delta.subtract(previous[uid][1])
                require(all(v >= 0 for v in delta.values()), 'counter_reset')
                (canary if trial else control).update(delta)
            duration = max(1, int(time.time() - measured_from))
            loads = server(duration)
            elapsed = int(time.time()) - start
            status = decision(elapsed, canary, control, loads, duration=duration)
            print(
                json.dumps(
                    dict(
                        seconds=elapsed,
                        status=status,
                        canary=canary,
                        control=control,
                        loads=loads,
                        reads_per_day=loads['reads'] * 86400 / duration if 'reads' in loads else None,
                    )
                ),
                flush=True,
            )
            if status != 'sampling':
                return status
        previous = rows
        time.sleep(max(0, min(15, start + CAP - time.time())))


def park():
    # Change the template and remove desired capacity in the same request.
    # A terminating pod can still own a GPU even with maxSurge=0.
    container = {'name': 'worker', 'env': [{'name': FLAG, 'value': 'false'}]}
    patch = {'spec': {'replicas': 0, 'template': {'spec': {'containers': [container]}}}}
    kubectl('patch', 'deployment', PB, '--type=strategic', '-p', json.dumps(patch))
    end = time.monotonic() + 600
    while pods(PB):
        require(time.monotonic() < end, 'drain_timeout')
        time.sleep(5)


def rollback():
    try:
        if active_rule()['active']:
            rule('set', RULE, '--inactive', '--reason', 'SCA-10327 canary stop', '--yes')
        require(not active_rule()['active'], 'rule_still_active')
    finally:
        park()  # Even a flag-store outage must stop the worker.
    scale_plan(hpa()['spec'], False)
    settings(deployment(PB)['template']['spec'], False, None)
    try:
        kubectl('scale', 'deployment', PB, '--current-replicas=0', '--replicas=1')
        kubectl('rollout', 'status', 'deployment/' + PB, '--timeout=1800s', timeout=1810)
        (pod,) = pods(PB)
        original = incarnation(pod)
        (container,) = [c for c in pod['spec']['containers'] if c['name'] == 'worker']
        (epoch,) = [int(e['value']) for e in container['env'] if e['name'] == START]
        before = scrape(pod, False, phase='rollback', start=epoch)
        for _ in range(60):
            time.sleep(5)
            (pod,) = pods(PB)
            require(incarnation(pod) == original, 'restart_changed')
            after = scrape(pod, False, phase='rollback', start=epoch)
            if after['windows'] > before['windows'] and after['gpu_seconds'] > before['gpu_seconds']:
                print('Verified fresh unboosted primary windows after restart', flush=True)
                break
        else:
            raise Refused('no_unboosted_work')
    finally:
        park()
    exchange(False)


def execute(action, start, fleet):
    if action == 'reserve':
        require(not active_rule()['active'], 'admission_open')
        require(3 <= fleet <= 12 and deployment(MAIN)['replicas'] == fleet == len(pods(MAIN)), 'fleet_changed')
        exchange(True)
        # The *old* recommendation may still be stabilized. At K=10 the
        # 10% tolerance by itself can keep all ten primaries indefinitely.
        # Give up one existing slot under CAS, never scale up to manufacture it.
        if deployment(MAIN)['replicas'] == fleet:
            kubectl('scale', 'deployment', MAIN, f'--current-replicas={fleet}', f'--replicas={fleet - 1}')
    elif action == 'watch':
        require(0 <= time.time() - start < CAP, 'invalid_start')
        require(deployment(PB)['replicas'] == 0 and not pods(PB), 'arm_before_start')
        require(2 <= len(pods(MAIN)) < fleet <= 12, 'slot_not_drained')
        require(not active_rule()['active'], 'premature_admission')
        try:
            status = observe(start)
        finally:
            rollback()
        print('Final gate', status, flush=True)
        require(status == 'clean', status)
    elif action == 'rollback':
        rollback()
    elif action == 'cleanup':
        require(start > 0 and time.time() - start >= 7200, 'hold_two_hours')
        state = active_rule()
        require(state['active'] and state['rollout_percentage'] == 100, 'not_full')
        require(not pods(PB) and deployment(PB)['replicas'] == 0, 'slot_still_occupied')
        scale_plan(hpa()['spec'], True)
        controls = pods(MAIN)
        require(len(controls) == deployment(MAIN)['replicas'] >= 3, 'primary_count')
        for pod in controls:
            require(ready(pod), 'primary_not_ready')
            (container,) = [c for c in pod['spec']['containers'] if c['name'] == 'worker']
            env = {e['name']: e.get('value') for e in container['env']}
            require(env.get(FLAG) == 'true' and START not in env, 'primary_not_full')
            scrape(pod, True, phase='cleanup', start=start)
        kubectl('delete', 'deployment/' + PB, 'podmonitoring/' + PB, '--ignore-not-found')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['reserve', 'watch', 'rollback', 'cleanup'])
    parser.add_argument('--since', type=int, default=0, help='canary epoch or, for cleanup, verified full-pool epoch')
    parser.add_argument('--fleet', type=int, default=0, help='primary replicas immediately before reserve')
    parser.add_argument('--execute', action='store_true', required=True)
    args = parser.parse_args()
    if private_read is None:
        sys.exit('private_reader_disabled')
    if args.action == 'watch':
        signal.signal(signal.SIGTERM, lambda *_: sys.exit('watch interrupted'))
    try:
        execute(args.action, args.since, args.fleet)
    except Refused as error:
        sys.exit(str(error))
    except Exception as error:
        sys.exit(f'Canary operation failed ({type(error).__name__}). Verify rollback now.')


if __name__ == '__main__':
    main()
