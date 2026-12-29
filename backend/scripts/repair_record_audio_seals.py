#!/usr/bin/env python3
"""Repair exact record_pending jobs after retained-tail proof; dry-run by default.

Input: private JSON array of exact pending job IDs (1..128, no discovery scan).
Dry-run with ro-prod or prod-operator; a separately authorized operator must use
prod-operator with --apply --approve-plan-sha256 DIGEST from the dry-run.
Firestore emulator use is refused. Reports include aggregate counts and closed
dispositions. The private cohort comparison omits the usual approval digest.
"""

import argparse
from contextlib import nullcontext
import json
import logging
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from database._client import get_firestore_client
from database.batch_pipeline_store import FirestoreStore
from utils.batch_pipeline.artifact_policy import artifacts_for
from utils.batch_pipeline.record_seal_cluster_repair import silent_dependencies
from utils.batch_pipeline.record_seal_pass import RecordingPass
from utils.batch_pipeline.record_seal_profile import ProofCounts
from utils.batch_pipeline.record_seal_repair import apply_seals, plan_seals, plan_summary
from utils.other.local_storage import create_storage_client
from utils.batch_pipeline.record_producer_proof import load_pusher_pod_proof


def read_job_ids(path):
    values = json.loads(Path(path).read_text())
    if (
        not isinstance(values, list)
        or not 1 <= len(values) <= 128
        or any(not isinstance(v, str) or not v or '/' in v or len(v) > 1500 for v in values)
        or len(set(values)) != len(values)
    ):
        raise ValueError('expected 1..128 unique exact job IDs')
    return values


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ids-file', required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--apply', action='store_true')
    mode.add_argument(
        '--diagnostics', action='store_true', help='dry-run only, include aggregate proof and decode counts'
    )
    parser.add_argument('--cohort-file', help='with --diagnostics, private JSON array of 118 canonical recording paths')
    parser.add_argument('--approve-plan-sha256')
    parser.add_argument(
        '--pusher-pods-file', help='private kubectl pusher pod List JSON; no environment payload needed'
    )
    parser.add_argument(
        '--pusher-pods-captured-at', help='RFC3339 capture time; inventory must be at most 5 minutes old'
    )
    parser.add_argument(
        '--producers-stopped',
        action='store_true',
        help='explicit operator attestation for legacy identity-less tokens only',
    )
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    allowed_tiers = ('prod-operator',) if args.apply else ('ro-prod', 'prod-operator')
    if os.getenv('FIRESTORE_EMULATOR_HOST') or os.getenv('GCP_AGENT_TIER') not in allowed_tiers:
        parser.error('wrong identity for requested operation')
    if args.apply and not args.approve_plan_sha256:
        parser.error('apply requires a dry-run plan digest')
    if bool(args.pusher_pods_file) != bool(args.pusher_pods_captured_at):
        parser.error('pod inventory file and capture time are required together')
    recordings = None
    if args.cohort_file is not None:
        if not args.diagnostics:
            parser.error('--cohort-file requires --diagnostics')
        try:
            recordings = RecordingPass(json.loads(Path(args.cohort_file).read_bytes()))
        except (OSError, ValueError, RecursionError):
            parser.error('cohort membership unavailable')
        if not recordings.available:
            parser.error('cohort membership unavailable')
    os.environ['OMI_ENV_STAGE'] = 'prod'
    counts = ProofCounts() if args.diagnostics else None
    with silent_dependencies() if args.diagnostics else nullcontext():
        job_ids = read_job_ids(args.ids_file)
        store = FirestoreStore('batch_pipeline_prod', firestore_client=get_firestore_client())
        proof = (
            load_pusher_pod_proof(args.pusher_pods_file, args.pusher_pods_captured_at)
            if args.pusher_pods_file
            else None
        )
        plan = plan_seals(
            store,
            job_ids,
            create_storage_client(),
            artifacts_for(store),
            producer_proof=proof,
            producers_stopped=args.producers_stopped,
            **({'proof_counts': counts} if counts is not None else {}),
        )
    report = plan_summary(plan)
    if counts is not None:
        report['diagnostics'] = counts.summary(plan)
        if recordings is not None:
            report.pop('plan_sha256')
            report['diagnostics']['exact_recordings'] = recordings.exact_summary(plan, counts.failures_by_entry)
    report['apply'] = args.apply
    if args.apply:
        report['outcomes'] = apply_seals(store, plan, args.approve_plan_sha256)
    print(json.dumps(report, sort_keys=True))


if __name__ == '__main__':
    try:
        main()
    except Exception:
        # Exception messages can carry identifiers or storage paths.
        print(json.dumps({'operation': 'record-seal-repair-v1', 'outcome': 'error'}))
        sys.exit(1)
