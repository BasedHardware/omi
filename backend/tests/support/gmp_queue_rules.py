"""Read the fleet metrics produced by GMP rules independently of serving-pod scrapes."""

import json
from pathlib import Path


def queue_recording_names() -> set[str]:
    path = Path(__file__).resolve().parents[2] / 'charts/monitoring/queue-flow/recording-rules.json'
    manifest = json.loads(path.read_text())
    assert manifest['kind'] == 'GlobalRules'
    return {rule['record'] for group in manifest['spec']['groups'] for rule in group['rules']}
