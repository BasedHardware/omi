#!/usr/bin/env python3
"""Validate and etag-fence an env-only update of the production notifications job (SCA-5350).

The forward sets exactly NOTES_PACKET_V2_MODE=off and CALLS_RECAP_MODE=off on the
notifications-job-1 container; the inverse removes exactly those two keys again. Any
other difference between the validated projection and the live job fails closed, and
nothing retries after an etag conflict. Built on the reviewed image-only helpers.
"""

import copy
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import URLError

import notifications_job_image_only as base

KEYS = {'NOTES_PACKET_V2_MODE': 'off', 'CALLS_RECAP_MODE': 'off'}
MODES = {'env-only-validate', 'env-only-apply'}
DIRECTIONS = {'forward', 'inverse'}
RECEIPT = 'notifications-env-receipt.json'

require = base.require


def without_keys(job):
    """Digest of the full job configuration (image included) with the two keys removed."""
    config = copy.deepcopy(base.configuration(job))
    container = base.app_container(config)
    container['env'] = [entry for entry in container.get('env', []) if entry['name'] not in KEYS]
    for entry in container['env']:
        base.normalize_blank(entry)
    encoded = json.dumps(config, sort_keys=True, separators=(',', ':')).encode()
    return hashlib.sha256(encoded).hexdigest()


def key_state(job):
    env = base.literal_env(job)
    return {name: env.get(name) for name in KEYS}


def require_state(job, direction):
    state = key_state(job)
    if direction == 'forward':
        require(all(entry is None for entry in state.values()), 'Forward requires both keys absent on the live job')
    else:
        require(
            all(entry == {'name': name, 'value': value} for (name, value), entry in zip(KEYS.items(), state.values())),
            'Inverse requires both keys set to off on the live job',
        )


def project(job, direction):
    target = copy.deepcopy(base.configuration(job))
    container = base.app_container(target)
    env = [entry for entry in container.get('env', []) if entry['name'] not in KEYS]
    if direction == 'forward':
        env.extend({'name': name, 'value': value} for name, value in KEYS.items())
    container['env'] = env
    return {**target, 'etag': job['etag']}


def assert_delta(result, target, baseline, direction):
    """The result must equal the target, and differ from the baseline only by the two keys."""
    base.assert_projection(result, target)
    require(without_keys(result) == without_keys(baseline), 'Env-only delta is not exactly the two keys')
    require_state(result, 'inverse' if direction == 'forward' else 'forward')


def change_env(request, *, mode, direction, generation, receipt=None):
    require(mode in MODES and direction in DIRECTIONS, 'Unknown env-only mode or direction')
    validate = mode == 'env-only-validate'
    baseline = request(base.JOB)
    base.require_live_generation(baseline, generation)
    require_state(baseline, direction)
    digest = without_keys(baseline)
    if not validate:
        require(
            receipt['job'] == base.JOB
            and receipt['direction'] == direction
            and receipt['uid'] == baseline['uid']
            and receipt['generation'] == generation
            and receipt['base_sha256'] == digest
            and receipt['terminal'] is True
            and receipt['applied'] is False,
            'Live job differs from the env-only validation receipt',
        )
        if direction == 'forward':
            require(receipt.get('inverse_validate_operation'), 'Forward receipt lacks the pre-apply inverse validation')

    target = project(baseline, direction)
    validated, validation_operation = base.patch_job(request, target, validate_only=True)
    assert_delta(validated, target, baseline, direction)
    inverse_operation = None
    if direction == 'forward':
        # Prove the inverse before any forward write: the job with both keys absent is the live
        # configuration itself, so Cloud Run must accept it unchanged against the same etag.
        inverse = project(baseline, 'inverse')
        validated_inverse, inverse_operation = base.patch_job(request, inverse, validate_only=True)
        base.assert_projection(validated_inverse, baseline)
        require_state(validated_inverse, 'forward')

    current = request(base.JOB)
    base.require_live_generation(current, generation)
    require(
        current['uid'] == baseline['uid'] and current['etag'] == baseline['etag'],
        'Cloud Run Job identity or etag changed during validation',
    )
    base.assert_projection(current, baseline)
    details = {
        'job': base.JOB,
        'direction': direction,
        'keys': sorted(KEYS),
        'uid': baseline['uid'],
        'generation': generation,
        'base_sha256': digest,
        'etag_sha256': hashlib.sha256(baseline['etag'].encode()).hexdigest(),
        'validate_operation': validation_operation,
        'inverse_validate_operation': inverse_operation,
        'terminal': True,
        'applied': False,
    }
    if validate:
        return details

    # Carry the validated etag through the last GET-to-PATCH race. No retry or etag
    # refresh after a conflict: the caller must validate again for fresh admission.
    operation = None
    try:
        applied, operation = base.patch_job(request, target, validate_only=False)
    except (TimeoutError, URLError):
        print('Cloud Run update outcome unknown. Checking live Job without resubmitting.', flush=True)
    else:
        assert_delta(applied, target, baseline, direction)
    deadline = time.monotonic() + 120
    next_generation = str(int(generation) + 1)
    while True:
        live = request(base.JOB)
        require(live['uid'] == baseline['uid'], 'Cloud Run Job identity changed after update')
        if operation is None and live.get('generation') == generation:
            require(live['etag'] == baseline['etag'], 'Cloud Run Job etag drift after ambiguous update')
            base.assert_projection(live, baseline)
            require(time.monotonic() < deadline, 'Cloud Run update outcome remains unconfirmed')
            time.sleep(2)
            continue
        require(live.get('generation') == next_generation, 'Unexpected post-update Cloud Run Job generation')
        assert_delta(live, target, baseline, direction)
        if live.get('observedGeneration') == next_generation and not live.get('reconciling'):
            state = live.get('terminalCondition', {}).get('state')
            require(state != 'CONDITION_FAILED', 'Cloud Run Job reconciliation failed')
            if state == 'CONDITION_SUCCEEDED':
                base.require_live_generation(live, next_generation)
                break
        require(time.monotonic() < deadline, 'Cloud Run Job reconciliation timed out')
        time.sleep(2)
    return {
        **details,
        'applied': True,
        'applied_generation': live['generation'],
        'applied_etag_sha256': hashlib.sha256(live['etag'].encode()).hexdigest(),
        'apply_operation': operation,
    }


def main():
    mode = os.environ['MODE']
    direction = os.environ['DIRECTION']
    generation = os.environ['EXPECTED_GENERATION']
    require(mode in MODES and direction in DIRECTIONS, 'Unknown env-only mode or direction')
    temp = Path(os.environ['RUNNER_TEMP'])
    receipt = None
    if mode == 'env-only-apply':
        receipt = json.loads((temp / 'notifications-env-validation' / RECEIPT).read_text())
    token = base.command('gcloud', 'auth', 'print-access-token')
    require(token, 'Cloud Run access token is missing')

    def request(path, body=None):
        return base.request_job(token, path, body)

    result = change_env(request, mode=mode, direction=direction, generation=generation, receipt=receipt)
    rendered = json.dumps(result, indent=2)
    if mode == 'env-only-validate':
        (temp / RECEIPT).write_text(rendered + '\n', encoding='utf-8')
    print(rendered)


def run_cli():
    try:
        main()
    except (ValueError, KeyError, TypeError, OSError, URLError, subprocess.CalledProcessError) as exc:
        sys.exit(f'Env-only operation failed: {exc}')


if __name__ == '__main__':
    run_cli()
