"""Offline chart and nested-log alert contracts; no cluster/cloud access."""

import json
from pathlib import Path
import re
import subprocess

import pytest
import yaml

BACKEND = Path(__file__).resolve().parents[2]
CHART = BACKEND / 'charts/batch-pipeline-worker'
DEPLOY = BACKEND / 'deploy/record-seal-sweeper'


def render(*args, namespace='prod-omi-backend', stage='prod'):
    # One values file per stage, as the deploy workflow renders it; layering another
    # stage over prod keeps prod-only settings such as firestoreDatabaseId.
    result = subprocess.run(
        [
            'helm',
            'template',
            'prod-omi-batch-pipeline-worker',
            str(CHART),
            '-n',
            namespace,
            '-f',
            str(CHART / f'{stage}_omi_batch-pipeline-worker_values.yaml'),
            '--set-string',
            'image.digest=sha256:' + 'a' * 64,
            *args,
        ],
        capture_output=True,
        text=True,
    )
    return result
