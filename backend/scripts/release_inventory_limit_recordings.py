#!/usr/bin/env python3
"""Release inventory-limit recordings for admission, one reviewed batch at a time (SCA-6215); dry-run by default.

Candidates are record_pending rows the drain marked `record_inventory_limited_at`. Only English rows whose
capture started more than 96 h ago qualify (past the 72 h historical tier, so no notifications, tasks, memories or
auto-summaries run), newest first. A release stamps `record_inventory_release` and `available_at = 1` (bulk stock
sorts after fresh recordings); the drain then lists up to 16384 objects at backlog priority, two at a time.
The first batch is at most 10 recordings; more needs `--mark-reviewed` after someone checked them. Total audio is
capped at `--max-audio-hours` (default 5000: GPU plus metered model cost stay under $100 at the high estimate).
`--apply` needs prod-operator and the plan digest of a dry-run. Prints counts, hours and the digest only; never ids.
Kill switch: RECORD_INVENTORY_RELEASE=off on the drain ignores every marker.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

PILOT_COUNT = 10
TIER_MARGIN_SECONDS = 96 * 3600
MAX_AUDIO_HOURS = 5000.0
MAX_CAPTURE_HOURS = 24.5
# Assumed L4 price over the dev-bench 112.6 audio-hours per GPU-hour (values.yaml); a dry-run cost, not a meter.
GPU_USD_PER_AUDIO_HOUR = 0.70 / 112.6
SCAN_LIMIT = 2000


def read_ledger(path):
    try:
        data = json.loads(Path(path).read_text())
    except FileNotFoundError:
        data = {}
    return {
        'released': int(data.get('released', 0)),
        'hours': float(data.get('hours', 0.0)),
        'reviewed': bool(data.get('reviewed')),
    }


def eligible(row, now):
    """Pure per-row rule; `row` carries state, marker presence, language and capture start (epoch) and hours."""
    return (
        row['state'] == 'record_pending'
        and not row['released']
        and row['language'] == 'en'
        and row['started_at'] is not None
        and now - row['started_at'] > TIER_MARGIN_SECONDS
        and 0 < row['hours'] <= MAX_CAPTURE_HOURS
    )


def plan_release(rows, ledger, *, count, now, max_hours=MAX_AUDIO_HOURS):
    """Newest-first selection within the pilot size, the per-run count and the total audio-hour cap."""
    room = count if ledger['reviewed'] else min(count, PILOT_COUNT - ledger['released'])
    chosen, hours = [], ledger['hours']
    for row in sorted((r for r in rows if eligible(r, now)), key=lambda r: -r['started_at']):
        if len(chosen) >= max(room, 0) or hours + row['hours'] > max_hours:
            break
        chosen.append(row)
        hours += row['hours']
    digest = hashlib.sha256(json.dumps(sorted(r['segment'] for r in chosen)).encode()).hexdigest()
    added = sum(r['hours'] for r in chosen)
    return {
        'selected': len(chosen),
        'audio_hours': round(added, 2),
        'gpu_usd_upper': round(added * GPU_USD_PER_AUDIO_HOUR, 2),
        'total_audio_hours_after': round(ledger['hours'] + added, 2),
        'plan_sha256': digest,
        'rows': chosen,
    }


def _seconds(value):
    return value.timestamp() if hasattr(value, 'timestamp') else None


def scan(client, namespace, now):
    from google.cloud.firestore_v1.base_query import FieldFilter

    jobs = client.collection(f'{namespace}_jobs')
    query = jobs.where(filter=FieldFilter('record_inventory_limited_at', '>', 0)).limit(SCAN_LIMIT)
    rows = []
    for doc in query.stream():
        job = doc.to_dict() or {}
        if job.get('state') != 'record_pending' or job.get('record_inventory_release'):
            continue
        conversation = (
            client.collection('users')
            .document(job['owner_id'])
            .collection('conversations')
            .document(job['conversation_id'])
            .get(field_paths=['language', 'started_at', 'finished_at'])
            .to_dict()
            or {}
        )
        started, finished = _seconds(conversation.get('started_at')), _seconds(conversation.get('finished_at'))
        rows.append(
            {
                'segment': doc.id,
                'state': 'record_pending',
                'released': False,
                'language': conversation.get('language'),
                'started_at': started,
                'hours': (finished - started) / 3600 if started and finished else 0.0,
            }
        )
    return rows


def apply_release(client, namespace, plan, batch_id, now):
    from google.cloud import firestore
    from utils.batch_pipeline.record_seal_repair import intake_wake_allowed

    released = 0
    for row in plan['rows']:
        ref = client.collection(f'{namespace}_jobs').document(row['segment'])

        @firestore.transactional
        def commit(tx):
            job = ref.get(transaction=tx).to_dict() or {}
            if (
                job.get('state') != 'record_pending'
                or job.get('record_inventory_release')
                or not intake_wake_allowed(job, now)
            ):
                return 0
            tx.update(
                ref,
                {
                    'record_inventory_release': {'batch_id': batch_id, 'audio_hours': row['hours'], 'released_at': now},
                    'available_at': 1,
                    'record_intake_retry_at': None,
                },
            )
            return 1

        released += commit(client.transaction())
    return released


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--ledger', required=True, help='private JSON file: released count, audio hours, reviewed')
    parser.add_argument('--batch-id', default='inventory-release-1')
    parser.add_argument('--count', type=int, default=PILOT_COUNT)
    parser.add_argument('--max-audio-hours', type=float, default=MAX_AUDIO_HOURS)
    parser.add_argument('--namespace', default='batch_pipeline_prod')
    parser.add_argument('--mark-reviewed', action='store_true', help='record that the first batch was checked')
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--approve-plan-sha256')
    args = parser.parse_args()
    ledger = read_ledger(args.ledger)
    if args.mark_reviewed:
        Path(args.ledger).write_text(json.dumps({**ledger, 'reviewed': True}))
        print(json.dumps({'operation': 'inventory-release-v1', 'reviewed': True}))
        return
    allowed = ('prod-operator',) if args.apply else ('ro-prod', 'prod-operator')
    if os.getenv('FIRESTORE_EMULATOR_HOST') or os.getenv('GCP_AGENT_TIER') not in allowed:
        parser.error('wrong identity for requested operation')
    if args.apply and not args.approve_plan_sha256:
        parser.error('apply requires a dry-run plan digest')
    if not 1 <= args.count <= 100:
        parser.error('--count must be 1..100')
    os.environ['OMI_ENV_STAGE'] = 'prod'
    from database._client import get_firestore_client

    client = get_firestore_client()
    now = time.time()
    plan = plan_release(
        scan(client, args.namespace, now), ledger, count=args.count, now=now, max_hours=args.max_audio_hours
    )
    report = {k: v for k, v in plan.items() if k != 'rows'}
    report['apply'] = args.apply
    if args.apply:
        if plan['plan_sha256'] != args.approve_plan_sha256:
            parser.error('plan digest differs from the dry-run; run the dry-run again')
        done = apply_release(client, args.namespace, plan, args.batch_id, now)
        Path(args.ledger).write_text(
            json.dumps(
                {
                    'released': ledger['released'] + done,
                    'hours': round(ledger['hours'] + sum(r['hours'] for r in plan['rows']), 2),
                    'reviewed': ledger['reviewed'],
                }
            )
        )
        report['released'] = done
    print(json.dumps(report, sort_keys=True))


if __name__ == '__main__':
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        # Exception messages can carry identifiers.
        print(json.dumps({'operation': 'inventory-release-v1', 'outcome': 'error'}))
        sys.exit(1)
