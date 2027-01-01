"""Offline gap inventory. Never opens a cloud client or writes an activation receipt."""

import argparse
import json
import sys
from itertools import groupby
from pathlib import Path


def regional_checks(routes, private_bucket, regional_bucket):
    """Read the entire collection, including legacy reservations without pending_for."""
    if not private_bucket or not regional_bucket or private_bucket == regional_bucket:
        raise ValueError('expected distinct private and regional buckets')
    for line, row in enumerate(routes, 1):
        if row['bucket'] == private_bucket:
            continue  # Private reservations never publish. Check their media separately.
        if row['bucket'] != regional_bucket:
            raise ValueError(f'unknown route bucket at line {line}')
        receipt = row.get('receipt') or {}
        yield line, bool(
            row.get('conversation_id')
            and row.get('published_for') == row['conversation_id']
            and not row.get('pending_for')
            and receipt.get('bucket') == regional_bucket
            and receipt.get('path') == row['path']
            and receipt.get('generation')
            and receipt.get('manifest_path')
            and receipt.get('manifest_generation')
        )


def private_checks(objects, private_bucket):
    """Join both private LISTs by shared pack directory. Ambiguous matches need review."""

    def pack(item):
        line, row = item
        prefix, name = row['name'].split('/', 1)
        if row['bucket'] != private_bucket or prefix not in ('raw-live', 'audio-outbox') or '/' not in name:
            raise ValueError(f'unexpected object at line {line}')
        return name.rsplit('/', 1)[0]

    previous = None
    for directory, entries in groupby(enumerate(objects, 1), pack):
        if previous is not None and directory <= previous:
            raise ValueError('private inventory must be sorted by pack directory')
        previous = directory
        media, manifests = [], []
        for line, row in entries:
            metadata = row.get('metadata') or {}
            if row['name'].startswith('raw-live/'):
                media.append((line, metadata.get('custody_manifest_path'), metadata.get('frame_schema')))
            elif metadata.get('format') == 'audio-custody-manifest-v1':
                manifests.append(row['name'])
        for line, expected, framed in media:
            # Unframed manifests can have a different filename digest than their media.
            yield line, len(media) == len(manifests) == 1 and (
                expected == manifests[0] or (not framed and not expected)
            )


def summarize(checks, label, findings):
    examined = matched = 0
    for line, ok in checks:
        examined += 1
        if ok:
            matched += 1
        else:
            print(f'{label} {line}', file=findings)
    return {'examined': examined, 'matched': matched}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--routes', type=Path, required=True)
    parser.add_argument('--objects', type=Path, required=True)
    parser.add_argument('--private-bucket', required=True)
    parser.add_argument('--regional-bucket', required=True)
    args = parser.parse_args()
    with args.routes.open(encoding='utf-8') as routes, args.objects.open(encoding='utf-8') as objects:
        regional = regional_checks(map(json.loads, routes), args.private_bucket, args.regional_bucket)
        private = private_checks(map(json.loads, objects), args.private_bucket)
        report = {
            'regional': summarize(regional, 'regional', sys.stderr),
            'private': summarize(private, 'private', sys.stderr),
        }
    print(json.dumps(report))
    if any(row['examined'] != row['matched'] for row in report.values()):
        sys.exit(1)
