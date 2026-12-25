#!/usr/bin/env python3
"""Read-only final pushd rollback inventory. Select the ro-prod tier first."""

import argparse
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from google.cloud import firestore
from google.oauth2.credentials import Credentials

from database.operator_firestore import operator_firestore_database
from database.record_pushd_inventory import count_receipt, marked_paths
from utils.batch_pipeline.record_producer_proof import DUAL_COVERAGE, operator_inventory_receipt, pod_list_path


def read_kubernetes(context):
    captured_at = datetime.now(timezone.utc).isoformat()
    result = subprocess.run(
        [
            'kubectl',
            '--context',
            context,
            '--request-timeout=15s',
            'get',
            '--raw',
            pod_list_path(DUAL_COVERAGE),
        ],
        check=True,
        timeout=20,
        capture_output=True,
    )
    return result.stdout, captured_at


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--context', required=True, help='explicit production Kubernetes context')
    args = parser.parse_args()
    if os.getenv('GCP_AGENT_TIER') != 'ro-prod' or os.getenv('FIRESTORE_EMULATOR_HOST'):
        parser.error('select ro-prod for the production inventory')
    access_token = subprocess.run(
        ['gcloud', 'auth', 'print-access-token'],
        check=True,
        timeout=15,
        capture_output=True,
        text=True,
    ).stdout.strip()
    if not access_token:
        raise ValueError('read-only credentials required')
    payload, captured_at = read_kubernetes(args.context)
    project = 'based-hardware'
    client = firestore.Client(
        project=project, credentials=Credentials(access_token), database=operator_firestore_database(project)
    )
    try:
        receipt = operator_inventory_receipt(count_receipt(client), payload, captured_at)
        receipt['paths'] = marked_paths(client) if receipt['count'] else []
    finally:
        client.close()
    print(json.dumps(receipt, sort_keys=True, allow_nan=False))


if __name__ == '__main__':
    logging.disable(logging.CRITICAL)
    try:
        main()
    except Exception:
        # SDK exceptions can contain private path or credential metadata.
        print(json.dumps({'operation': 'record-pushd-token-inventory', 'outcome': 'error'}))
        sys.exit(1)
