"""Golden record_projection_rebuild marker ids, from Python's own marker_id.

Run from backend-go/internal/adapters/pushdprojection with the backend's Python 3.11:
    ../../../../backend/.venv/bin/python testdata/generate.py > testdata/marker_ids.json
A case whose "id" is null is one marker_id refuses.
"""

import json
from pathlib import Path
import sys

assert sys.version_info[:2] == (3, 11)
sys.path.insert(0, str(Path(__file__).resolve().parents[5] / 'backend'))

from database.record_projection_rebuild import marker_id

CASES = [
    ('owner', 'capture'),
    ('a', 'b'),
    ('quote"q', 'back\\slash'),
    ('nl\ncr\rtab\tbs\bff\f', 'ctl\x00\x01\x1f\x7f'),
    ('<html>&amp;', "apos'"),
    ('ownér', 'café\u0080ÿ'),
    ('日本語', '  ﻿￿'),
    ('emoji\U0001f600', '\U00010000\U0010ffff'),
    ('a' * 256, 'é' * 128),
    ('é' * 128, '\U0001f600' * 64),
    # refused by marker_id
    ('', 'capture'),
    ('owner', ''),
    ('own/er', 'capture'),
    ('owner', 'cap/ture'),
    ('a' * 257, 'capture'),
    ('owner', 'é' * 128 + 'a'),
    ('owner', '\U0001f600' * 64 + 'a'),
]


def oracle(uid, cid):
    try:
        return marker_id(uid, cid)
    except ValueError:
        return None


rows = [{'uid': uid, 'cid': cid, 'id': oracle(uid, cid)} for uid, cid in CASES]
print(json.dumps(rows, indent=1))
