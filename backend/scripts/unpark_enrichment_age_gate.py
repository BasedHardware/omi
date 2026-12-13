#!/usr/bin/env python3
"""Digest-approved age-gate unpark; default dry-run, counts and digest only.

Dry-run requires ro-prod or prod-operator. Apply requires prod-operator and the
fresh dry-run plan digest. The checkpoint is private, newest-first keyset state:
keep the input unchanged between dry-run and apply, advance only after settling
the page, and start refused rows from the beginning after remediation. Both modes
require the confirmed serving age window. A changed page requires a new dry-run.
ENRICHMENT_AGE_GATE_UNPARK_ENABLED=false disables apply before any client access.

--held-backlog-since <ISO time> (experiment held_backlog_summaries) pages the result log's
catch-up commits since that time instead of the parked index, and plans only conversations a
held backlog result created. Those rows are outside the age window by definition, so each must
pass the age gate's exemption instead (rule on for the owner, paid plan, not a v3 recording) and
is unparked with the held_backlog_capture marker. Its checkpoint is a result-log key.
"""

import argparse
from datetime import datetime
import json
import logging
import math
import os
from pathlib import Path
import re
import sys
import tempfile
import time

from google.cloud import firestore

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from database.operator_firestore import operator_firestore_database
from config import enrichment as enrichment_config
from utils.enrichment import age_gate
from utils.enrichment.unpark import OPERATION, apply_unpark, discover, discover_held_backlog, plan_unpark, summary
from utils.rollout_cohorts import configure_rollout_runtime

PROJECT = 'based-hardware'
TASKS_LOCATION = 'us-central1'
NAMESPACE = 'batch_pipeline_prod'
SCRATCH = Path('/Volumes/Ephemeral/scratch')


class CountsOnlyParser(argparse.ArgumentParser):
    def error(self, message):
        self.reject()

    def reject(self, reason=None):
        report = {'operation': OPERATION, 'outcome': 'invalid_arguments'}
        if reason is not None:
            report['reason'] = reason
        print(json.dumps(report))
        raise SystemExit(2)


def private_cursor_parent(path, *, scratch_root=None):
    path = Path(path)
    parent = path.parent.resolve()
    root = SCRATCH.resolve() if scratch_root is None else Path(scratch_root).resolve()
    if scratch_root is not None and (
        not root.is_dir() or root.stat().st_uid != os.geteuid() or root.stat().st_mode & 0o777 != 0o700
    ):
        raise ValueError('custom scratch root must be owned by the operator and private (0700)')
    if (
        not parent.is_relative_to(root)
        or not parent.is_dir()
        or parent.stat().st_mode & 0o777 != 0o700
        or not os.access(parent, os.W_OK | os.X_OK)
        or (parent / path.name).is_dir()
    ):
        raise ValueError('cursor directory must be private scratch (0700)')
    return parent


def write_cursor(path, after, *, scratch_root=None):
    """Atomically checkpoint an opaque page key under private scratch only."""
    path = Path(path)
    parent = private_cursor_parent(path, scratch_root=scratch_root)
    with tempfile.NamedTemporaryFile(mode='w', dir=parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            json.dump({'after': after}, handle)
            handle.flush()
            os.fsync(handle.fileno())
            os.replace(temporary, parent / path.name)
        finally:
            temporary.unlink(missing_ok=True)


def main(argv=None):
    parser = CountsOnlyParser(description=__doc__)
    parser.add_argument('--limit', type=int, default=128)
    parser.add_argument('--after-file')
    parser.add_argument('--next-file', required=True)
    parser.add_argument('--scratch-root', type=Path, help='Existing operator-owned scratch directory with mode 0700')
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--approve-plan-sha256')
    parser.add_argument('--pace-seconds', type=float, default=1.0)
    parser.add_argument(
        '--serving-max-age-hours', type=float, required=True, help='Confirmed effective age window of the serving fleet'
    )
    parser.add_argument('--held-backlog-since', help='ISO time: plan held backlog conversations committed since then')
    args = parser.parse_args(argv)
    logging.disable(logging.CRITICAL)
    allowed = {'prod-operator'} if args.apply else {'ro-prod', 'prod-operator'}
    if (
        os.getenv('FIRESTORE_EMULATOR_HOST')
        or os.getenv('SERVICE_ACCOUNT_JSON')
        or os.getenv('GCP_AGENT_TIER') not in allowed
    ):
        parser.reject('identity')
    if args.apply and not enrichment_config.age_gate_unpark_enabled():
        parser.reject('apply_disabled')
    if not 1 <= args.limit <= 128:
        parser.reject('limit')
    if not 0 <= args.pace_seconds <= 60:
        parser.reject('pace')
    if args.apply and not re.fullmatch(r'[0-9a-f]{64}', args.approve_plan_sha256 or ''):
        parser.reject('approval_digest')
    if args.serving_max_age_hours < 0 or not math.isfinite(args.serving_max_age_hours * 3600):
        parser.reject('serving_age_window')
    try:
        private_cursor_parent(args.next_file, scratch_root=args.scratch_root)
        same_cursor = args.after_file and Path(args.after_file).resolve() == Path(args.next_file).resolve()
    except (OSError, RuntimeError, ValueError):
        parser.reject('cursor_path')
    if same_cursor:
        parser.reject('cursor_conflict')
    since = None
    if args.held_backlog_since is not None:
        try:
            parsed = datetime.fromisoformat(args.held_backlog_since.replace('Z', '+00:00'))
        except ValueError:
            parser.reject('held_backlog_since')
        if parsed.tzinfo is None:
            parser.reject('held_backlog_since')
        since = parsed.timestamp()
    os.environ['OMI_ENV_STAGE'] = 'prod'
    os.environ['ENRICHMENT_MAX_AGE_HOURS'] = str(args.serving_max_age_hours)
    after = json.loads(Path(args.after_file).read_text())['after'] if args.after_file else None
    client = firestore.Client(project=PROJECT, database=operator_firestore_database(PROJECT))
    if since is None:
        document_ids, next_after = discover(client, limit=args.limit, after=after)
    else:
        configure_rollout_runtime()  # The exemption reads the owner's held_backlog_summaries rule.
        document_ids, next_after = discover_held_backlog(
            client, namespace=NAMESPACE, since=since, limit=args.limit, after=after
        )
    plan = plan_unpark(
        client, document_ids, now=time.time(), max_age_seconds=age_gate.max_age_seconds(), held=since is not None
    )
    report = {
        **summary(plan),
        'rows_scanned': len(document_ids),
        'apply': args.apply,
        'project': PROJECT,
        'serving_max_age_hours': args.serving_max_age_hours,
    }
    if args.apply and args.approve_plan_sha256 != plan['plan_sha256']:
        report.pop('plan_sha256')
        print(json.dumps({**report, 'outcome': 'plan_changed'}, sort_keys=True))
        return
    # Validate and persist the next private checkpoint before any data mutation.
    # It does not advance the input; the operator chooses when to use it.
    write_cursor(args.next_file, next_after, scratch_root=args.scratch_root)
    if args.apply:
        os.environ['SYNC_TASKS_PROJECT'] = PROJECT
        os.environ['SYNC_TASKS_LOCATION'] = TASKS_LOCATION
        os.environ['DEMAND_PROCESSING_ENABLED'] = 'false'
        report['outcomes'] = apply_unpark(client, plan, args.approve_plan_sha256, pace_seconds=args.pace_seconds)
    print(json.dumps(report, sort_keys=True))


def run_cli():
    try:
        main()
    except Exception as exc:
        print(json.dumps({'operation': OPERATION, 'outcome': 'error', 'error': type(exc).__name__}))
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(run_cli())
