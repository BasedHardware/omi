"""Offline gap inventory. Never opens a cloud client or writes an activation receipt."""

import argparse
import json
import sys
from heapq import merge
from itertools import groupby
from operator import itemgetter
from pathlib import Path


def _published(row, regional_bucket):
    receipt = row.get('receipt') or {}
    return (
        row.get('conversation_id')
        and row.get('published_for') == row['conversation_id']
        and not row.get('pending_for')
        and receipt.get('bucket') == regional_bucket
        and receipt.get('path') == row['path']
        and receipt.get('generation')
        and receipt.get('manifest_path')
        and receipt.get('manifest_generation')
    )


def _directory(path, prefix, line):
    root, _, name = path.partition('/')
    if root != prefix or '/' not in name:
        raise ValueError(f'unexpected {prefix} path at line {line}')
    return name.rsplit('/', 1)[0]


def _private_objects(objects, private_bucket):
    for line, row in enumerate(objects, 1):
        if row['bucket'] != private_bucket:
            raise ValueError(f'unexpected object bucket at line {line}')
        name = row['name']
        if name.startswith('raw-live/'):
            yield _directory(name, 'raw-live', line), 'private-media', line, row
        else:
            directory = _directory(name, 'audio-outbox', line)
            if (row.get('metadata') or {}).get('format') == 'audio-custody-manifest-v1':
                yield directory, 'private-manifest', line, row


def _check_pack(entries):
    reservations, media, manifests = [], [], []
    for _, label, line, row in entries:
        if label == 'private-route':
            reservations.append((line, row['path']))
        elif label == 'private-media':
            media.append((line, row))
        else:
            manifests.append((line, row['name']))

    names = {row['name'] for _, row in media}
    for line, path in reservations:
        yield 'private-route', line, path in names

    # Unframed manifests can have a different filename digest than their media.
    paired = False
    if len(media) == len(manifests) == 1:
        metadata = media[0][1].get('metadata') or {}
        expected = metadata.get('custody_manifest_path')
        paired = expected == manifests[0][1] or (not metadata.get('frame_schema') and not expected)
    for line, _ in media:
        yield 'private-media', line, paired
    for line, _ in manifests:
        yield 'private-manifest', line, paired


def audit(routes, objects, private_bucket, regional_bucket, findings):
    """Read each export once, keeping only one private pack in memory."""
    if not private_bucket or not regional_bucket or private_bucket == regional_bucket:
        raise ValueError('expected distinct private and regional buckets')
    report = {bucket: {'examined': 0, 'matched': 0} for bucket in ('regional', 'private')}

    def record(bucket, label, line, ok):
        report[bucket]['examined'] += 1
        if ok:
            report[bucket]['matched'] += 1
        else:
            print(f'{label} {line}', file=findings)

    def private_reservations():
        # Include legacy regional reservations without pending_for in the same pass.
        for line, row in enumerate(routes, 1):
            if row['bucket'] == private_bucket:
                yield _directory(row['path'], 'raw-live', line), 'private-route', line, row
            elif row['bucket'] == regional_bucket:
                record('regional', 'regional', line, _published(row, regional_bucket))
            else:
                raise ValueError(f'unknown route bucket at line {line}')

    by_directory = itemgetter(0)
    inventory = merge(private_reservations(), _private_objects(objects, private_bucket), key=by_directory)
    previous = None
    for directory, entries in groupby(inventory, by_directory):
        if previous is not None and directory <= previous:
            raise ValueError('private inventory must be sorted by pack directory')
        previous = directory
        for label, line, ok in _check_pack(entries):
            record('private', label, line, ok)
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--routes', type=Path, required=True)
    parser.add_argument('--objects', type=Path, required=True)
    parser.add_argument('--private-bucket', required=True)
    parser.add_argument('--regional-bucket', required=True)
    args = parser.parse_args()
    with args.routes.open(encoding='utf-8') as routes, args.objects.open(encoding='utf-8') as objects:
        report = audit(
            map(json.loads, routes), map(json.loads, objects), args.private_bucket, args.regional_bucket, sys.stderr
        )
    print(json.dumps(report))
    if any(row['examined'] != row['matched'] for row in report.values()):
        sys.exit(1)
