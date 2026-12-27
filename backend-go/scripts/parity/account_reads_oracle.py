"""Record Python's answers for the account-reads unit (SCA-9201).

Runs the Python handlers' own projection code on fixed stored documents, with Firestore
replaced by the document under test, and writes the replies the Go adapter tests replay.
Usage, from backend-go:
  ENCRYPTION_SECRET=<any 32+ chars> ADMIN_KEY=<any> FIRESTORE_EMULATOR_HOST=127.0.0.1:1 \
  GOOGLE_CLOUD_PROJECT=demo-oracle ../backend/.venv/bin/python scripts/parity/account_reads_oracle.py
Stored timestamps are written {"$time": "<RFC 3339>"} in testdata, as Firestore returns datetimes.
"""

import json
import sys
from datetime import datetime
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


def stored(doc):
    """Turn {"$time": ...} placeholders into the datetimes Firestore returns."""
    if isinstance(doc, dict):
        if set(doc) == {'$time'}:
            return datetime.fromisoformat(doc['$time'].replace('Z', '+00:00'))
        return {k: stored(v) for k, v in doc.items()}
    return doc


def deletion(marker, held, backlog, hold=None):
    from fastapi import HTTPException
    from pydantic import ValidationError
    import routers.account_deletion as router
    from database import legal_holds
    from services.users import account_deletion as service

    service.deletion_marker_db.read_account_deletion_marker = lambda uid: stored(marker)
    service.read_held_audio_summary = lambda uid: stored(held) or {}
    service.processing_backlog_db.read_processing_backlog_summary = lambda uid: stored(backlog) or {}
    document = SimpleNamespace(exists=hold is not None, to_dict=lambda: hold)
    service.assert_account_deletion_permitted = lambda uid: legal_holds._assert_hold_inactive(document)
    try:
        result = router.get_account_deletion_status_endpoint(uid=OWNER)
        return 200, jsonable_encoder(router.AccountDeletionStatusResponse.model_validate(result))
    except HTTPException as error:
        return error.status_code, {'detail': error.detail}
    except ValidationError:
        return 500, None


PENDING = {'wipe_status': 'pending_deletion', 'wipe_due_at': {'$time': '2026-12-29T04:00:00Z'}, 'wipe_job_id': 'j'}
HOLD = {'schema_version': 'legal_hold.v1', 'issuer': 'admin', 'active': True}
DELETION = [
    ('none', None, None, None),
    ('pending', PENDING, {'count': 3, 'seconds': 120.5, 'version': 2}, {'count': '2', 'seconds': -5}),
    ('pending micros', {**PENDING, 'wipe_due_at': {'$time': '2026-12-29T04:00:00.123456Z'}}, None, None),
    ('pending no due', {'wipe_status': 'pending_deletion'}, None, None),
    ('immediate', {'wipe_status': 'pending', 'wipe_due_at': {'$time': '2026-12-29T04:00:00Z'}}, None, None),
    ('cancelled', {'wipe_status': 'cancelled'}, {'count': 0}, {'count': 7, 'seconds': 99.9}),
    ('empty status', {'wipe_status': ''}, None, None),
    ('odd counts', {'wipe_status': 'failed'}, {'count': True, 'seconds': 'abc'}, {'count': 1e3, 'seconds': ' 1e3 '}),
    ('marker without status', {'wipe_job_id': 'j'}, None, None),
    ('numeric status', {'wipe_status': 3}, None, None),
    ('pending on hold', PENDING, None, None, HOLD),
    ('pending, hold released', PENDING, None, None, {**HOLD, 'active': False}),
    ('pending, unreadable hold', PENDING, None, None, {**HOLD, 'issuer': 'someone'}),
    ('immediate on hold', {'wipe_status': 'pending'}, None, None, HOLD),
    ('stored hold', {'wipe_status': 'blocked_operational_hold'}, None, None),
    ('completed on hold', {'wipe_status': 'completed'}, None, None, HOLD),
    ('restored on hold', {'wipe_status': 'cancelled'}, None, None, HOLD),
    ('no deletion, on hold', None, None, None, HOLD),
]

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
    rows = []
    for name, marker, held, backlog, *hold in DELETION:
        status, body = deletion(marker, held, backlog, *hold)
        row = dict(name=name, marker=marker, held=held, backlog=backlog, status=status, body=body)
        rows.append(row | {'hold': hold[0]} if hold else row)
    (OUT / 'deletion.json').write_text(json.dumps(rows, indent=1, sort_keys=True) + '\n')


if __name__ == '__main__':
    main()
