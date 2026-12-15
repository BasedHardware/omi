"""Record Python's answers for the account-reads unit (SCA-9201).

Runs the Python handlers' own projection code on fixed stored documents, with Firestore
replaced by the document under test, and writes the replies the Go adapter tests replay.
Usage, from backend-go:
  ENCRYPTION_SECRET=<any 32+ chars> ADMIN_KEY=<any> FIRESTORE_EMULATOR_HOST=127.0.0.1:1 \
  GOOGLE_CLOUD_PROJECT=demo-oracle ../backend/.venv/bin/python scripts/parity/account_reads_oracle.py
"""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'backend'))

from fastapi.encoders import jsonable_encoder  # noqa: E402

OWNER = 'uid-account-reads'
OUT = Path(__file__).resolve().parents[2] / 'internal/adapters/accountreadsstore/testdata'


def snapshot(doc):
    path = f'users/{OWNER}/account_cutover/state'
    return SimpleNamespace(exists=True, to_dict=lambda: dict(doc), id='state', reference=SimpleNamespace(path=path))


def control(doc, headers):
    from database import account_cutover as db
    from database.read_boundary import MalformedDocError
    from utils.account_cutover.control import build_account_cutover_control

    try:
        record = db.default_legacy_record(OWNER) if doc is None else db._parse_bound_record(OWNER, snapshot(doc))
    except MalformedDocError:
        return 503, {'detail': {'code': 'account_cutover_state_unavailable', 'retryable': True}}
    body = build_account_cutover_control(
        record,
        platform=headers.get('X-App-Platform'),
        x_app_build=headers.get('X-App-Build'),
        x_app_version=headers.get('X-App-Version'),
    )
    return 200, jsonable_encoder(body)


CONTROL = [
    ('absent', None, {}),
    ('legacy', {'uid': OWNER, 'state': 'legacy', 'ui_generation': 3, 'api_generation': 4}, {}),
    ('migrating', {'uid': OWNER, 'state': 'migrating', 'checkpoint_phase': 'inventory', 'account_generation': 2}, {}),
    ('migrating ios', {'uid': OWNER, 'state': 'migrating'}, {'X-App-Platform': 'ios', 'X-App-Version': '1.0+11'}),
    ('new', {'uid': OWNER, 'state': 'new', 'data_plane': 'cell', 'destination_backend_bound': True}, {}),
    ('migrated', {'uid': OWNER, 'state': 'migrated', 'ui_generation': 1, 'api_generation': 1}, {}),
    (
        'stranded',
        {'uid': OWNER, 'state': 'rolled_back_stranded', 'stranded_new_data': True, 'manifest_id': 'm-1', 'checkpoint_token': 't'},
        {},
    ),
    ('full', {'schema_version': 1, 'uid': OWNER, 'state': 'legacy', 'offline_queue_instruction': 'drain'}, {}),
    ('wrong uid', {'uid': 'someone-else', 'state': 'legacy'}, {}),
    ('missing uid', {'state': 'legacy'}, {}),
    ('unknown state', {'uid': OWNER, 'state': 'paused'}, {}),
    ('unknown field', {'uid': OWNER, 'updated_at': 1}, {}),
    ('negative generation', {'uid': OWNER, 'account_generation': -1}, {}),
    ('bad manifest', {'uid': OWNER, 'manifest_id': '-x'}, {}),
    ('schema 2', {'uid': OWNER, 'schema_version': 2}, {}),
]


def main():
    rows = []
    for name, doc, headers in CONTROL:
        status, body = control(doc, headers)
        rows.append(dict(name=name, doc=doc, headers=headers, status=status, body=body))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / 'control.json').write_text(json.dumps(rows, indent=1, sort_keys=True) + '\n')


if __name__ == '__main__':
    main()
