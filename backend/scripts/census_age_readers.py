"""Pin the active census age rules before changing their datasource."""

from __future__ import annotations

import hashlib
import json
from functools import cache
from pathlib import Path


@cache
def reviewed() -> dict[str, str]:
    # Normalized definitions from alerts/batch-census.json at e94f1d96ee20.
    path = Path(__file__).resolve().parents[1] / 'charts/monitoring/census-age-preimages.json'
    return json.loads(path.read_text())


def matches(rule: dict, comparable) -> bool:
    """Require the active, reviewed definition after Grafana normalization."""
    uid = rule.get('uid')
    if uid not in reviewed() or rule.get('isPaused') is not False or rule.get('provenance', '') not in ('', 'api'):
        return False
    fields = comparable(rule)
    encoded = json.dumps(fields, sort_keys=True, separators=(',', ':')).encode()
    return hashlib.sha256(encoded).hexdigest() == reviewed()[uid]
