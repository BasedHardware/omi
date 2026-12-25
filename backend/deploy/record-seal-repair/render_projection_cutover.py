#!/usr/bin/env python3
"""Prepare offline, narrowly scoped forward and inverse packets for SCA-6848."""

import argparse
from copy import deepcopy
import json
from pathlib import Path
import subprocess
from uuid import uuid4

import yaml

from render_stock_drain_patch import IMAGE, dump, patches, require, target

NAMESPACE = 'prod-omi-backend'
RELEASE = 'prod-omi-batch-pipeline-worker'
CHART = Path(__file__).resolve().parents[2] / 'charts' / 'batch-pipeline-worker'
INTAKE_IMAGE = 'gcr.io/based-hardware/backend@sha256:8052dac1362088e7ac72258148d0e2aed07ea065880b6b7bde26917d55a19141'
PRIMARY_INTAKE_DIGEST = 'sha256:d218bd9960da559241e11a5805372af42dd1be9046d40da2d9ee568bf981b48c'
STANDALONE = {'name': 'RECORD_PROJECTION_STANDALONE', 'value': 'true'}
ANNOTATION = 'omi.me/projection-cutover'
RESOURCES = {
    ('CronJob', 'record-projection-consume'): 'apis/batch/v1',
    ('CronJob', 'record-projection-census'): 'apis/batch/v1',
    ('PodMonitoring', 'record-projection-rebuild'): 'apis/monitoring.googleapis.com/v1',
}


def render(repair_image, projection_image):
    overrides = []
    for key, image in [('recordSealRepair', repair_image), ('recordProjectionRebuild', projection_image)]:
        require(IMAGE.fullmatch(image), f'{key} requires a digest-pinned image')
        repository, digest = image.split('@')
        overrides.extend([f'{key}.imageRepository={repository}', f'{key}.imageDigest={digest}'])
    command = [
        'helm',
        'template',
        RELEASE,
        str(CHART),
        '--namespace',
        NAMESPACE,
        '-f',
        str(CHART / 'prod_omi_batch-pipeline-worker_values.yaml'),
        '-f',
        str(CHART / 'prod_projection_jobs_values.yaml'),
        '--set-string',
        ','.join([*overrides, f'image.digest={PRIMARY_INTAKE_DIGEST}']),
        '--show-only',
        'templates/record-seal-repair.yaml',
        '--show-only',
        'templates/record-projection-rebuild.yaml',
    ]
    return [doc for doc in yaml.safe_load_all(subprocess.check_output(command, text=True)) if doc]


def prepare(live, repair_image, projection_image, out):
    _, _, intake = target(live)
    require(live['metadata']['generation'] == 57 and intake['image'] == INTAKE_IMAGE, 'repair intake drifted')
    require(not any(entry['name'] == STANDALONE['name'] for entry in intake['env']), 'standalone flag already present')
    docs = render(repair_image, projection_image)
    require(len(docs) == 5, 'unexpected chart resource count')
    by_key = {(doc['kind'], doc['metadata']['name']): doc for doc in docs}
    require(
        set(by_key) == set(RESOURCES) | {('CronJob', 'record-seal-repair'), ('PodMonitoring', 'record-seal-repair')},
        'unexpected chart resources',
    )

    repair = by_key[('CronJob', 'record-seal-repair')]
    rendered = repair['spec']['jobTemplate']['spec']['template']['spec']['containers'][0]
    require(rendered['name'] == 'repair' and rendered['image'] == repair_image, 'unexpected rendered repair image')
    require(STANDALONE in rendered['env'], 'chart did not enable standalone projection')
    candidate = deepcopy(live)
    _, _, container = target(candidate)
    container['image'] = rendered['image']
    container['env'].append(STANDALONE)

    marker = str(uuid4())
    out.mkdir(mode=0o700)
    forward = patches(live, candidate['spec'])
    inverse = patches(candidate, live['spec'])
    dump(out / 'repair-forward.json', forward)
    # In a single dry-run request, the object's resourceVersion stays at intake.
    dump(out / 'repair-roundtrip.json', forward + inverse)
    dump(
        out / 'receipt.json',
        {'marker': marker, 'uid': live['metadata']['uid'], 'before': live['spec'], 'after': candidate['spec']},
    )
    for kind, name in RESOURCES:
        doc = by_key[(kind, name)]
        doc['metadata']['namespace'] = NAMESPACE
        doc['metadata'].setdefault('annotations', {})[ANNOTATION] = marker
        if kind == 'CronJob':
            projection = doc['spec']['jobTemplate']['spec']['template']['spec']['containers'][0]
            require(projection['image'] == projection_image, 'unexpected rendered projection image')
        dump(out / f'{name}.json', doc)


def rollback(receipt, current, out):
    metadata = current['metadata']
    require(metadata['namespace'] == NAMESPACE, 'wrong namespace')
    key = current['kind'], metadata['name']
    if key == ('CronJob', 'record-seal-repair'):
        target(current)
        require(
            metadata['uid'] == receipt['uid'] and current['spec'] == receipt['after'], 'repair changed since cutover'
        )
        dump(out, patches(current, receipt['before']))
        return

    require(key in RESOURCES, 'unexpected rollback resource')
    require(metadata.get('annotations', {}).get(ANNOTATION) == receipt['marker'], 'wrong cutover marker')
    require(metadata.get('uid') and metadata.get('resourceVersion'), 'resource identity required')
    dump(
        out,
        {
            'apiVersion': 'v1',
            'kind': 'DeleteOptions',
            'propagationPolicy': 'Foreground',
            'preconditions': {key: metadata[key] for key in ('uid', 'resourceVersion')},
        },
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    forward = commands.add_parser('prepare')
    forward.add_argument('--intake', type=Path, required=True)
    forward.add_argument('--repair-image', required=True)
    forward.add_argument('--projection-image', required=True)
    forward.add_argument('--out', type=Path, required=True)
    inverse = commands.add_parser('rollback')
    inverse.add_argument('--receipt', type=Path, required=True)
    inverse.add_argument('--current', type=Path, required=True)
    inverse.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    if args.command == 'prepare':
        prepare(json.loads(args.intake.read_text()), args.repair_image, args.projection_image, args.out)
    else:
        rollback(json.loads(args.receipt.read_text()), json.loads(args.current.read_text()), args.out)


if __name__ == '__main__':
    main()
