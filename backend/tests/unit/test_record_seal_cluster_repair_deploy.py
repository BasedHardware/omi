"""Offline rendered chart contracts for independent concurrent repair."""

import json
from pathlib import Path
import re
import subprocess

import yaml
from utils.batch_pipeline.record_seal_reasons import PROOF_REASONS

from tests.unit.test_record_seal_sweeper_deploy import render, CHART


def documents(*args):
    result = render(*args)
    assert result.returncode == 0, result.stderr
    return {(doc['kind'], doc['metadata']['name']): doc for doc in yaml.safe_load_all(result.stdout) if doc}


def test_retired_recording_jobs_and_their_rbac_are_absent():
    docs = documents()
    assert not [name for kind, name in docs if 'record-seal' in name]
    assert any(kind == 'Deployment' for kind, name in docs)
