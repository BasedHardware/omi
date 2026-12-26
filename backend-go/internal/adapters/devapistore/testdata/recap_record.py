"""Refresh recap_vectors.json: run from backend-go with ../backend/.venv/bin/python.

Each input is a stored daily_summaries document in JSON, with {"$time": ISO} for a Firestore
timestamp and {"$float": "nan"} for a non-finite float. The expectation is what the Developer
API serves for it: require_daily_summary's parse and JSON check
(backend/utils/daily_summary_validation.py:21-30), then FastAPI's DailySummaryResponse dump,
with and without the memory redaction (backend/utils/developer_item_reads.py:21-41).
None means Python refuses the recap (skipped in a list, 503 on detail).
"""

import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[5] / 'backend'))

from models.daily_summary import DailySummaryResponse  # noqa: E402
from utils.daily_summary_read_contract import redact_daily_summary_memories_dict  # noqa: E402

HERE = Path(__file__).parent


def decode(value):
    if isinstance(value, dict):
        if set(value) == {'$time'}:
            return datetime.fromisoformat(value['$time'])
        if set(value) == {'$float'}:
            return float(value['$float'])
        return {k: decode(v) for k, v in value.items()}
    if isinstance(value, list):
        return [decode(v) for v in value]
    return value


def served(doc, redact):
    try:
        parsed = DailySummaryResponse.model_validate(doc)
        json.dumps(parsed.model_dump(mode='json'), allow_nan=False)
    except (ValueError, TypeError):
        return None
    if redact:
        parsed = DailySummaryResponse.model_validate(
            redact_daily_summary_memories_dict(parsed.model_dump(), keep_empty_list=True)
        )
    return parsed.model_dump(mode='json')


cases = json.loads((HERE / 'recap_inputs.json').read_text())
out = []
for case in cases:
    doc = decode(case['doc'])
    out.append({'name': case['name'], 'doc': case['doc'], 'full': served(doc, False), 'redacted': served(doc, True)})
(HERE / 'recap_vectors.json').write_text(json.dumps(out, indent=1, ensure_ascii=False) + '\n')
