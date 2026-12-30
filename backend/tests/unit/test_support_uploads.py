"""Upload status counts receipts, never transcripts or raw job identifiers."""

from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from config.sync_owner_cancel import OWNER_CANCEL_REQUESTED_FIELD
from database.support_actions import ActionContext, ActionRecord
from scripts.support import ops
from utils.support import uploads

NOW = datetime(2026, 1, 31, tzinfo=timezone.utc)
GATED = {'state': 'result_ready', 'stt_route': {'stt_route': 'provider'}, 'fresh_capture': False}


def invoke(monkeypatch, rows, pieces, uid='test', apply=False):
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    client = Mock()
    monkeypatch.setattr(uploads, 'account_deletion_firestore_client', lambda: client)
    monkeypatch.setattr(uploads, '_receipts', lambda client, uid: iter(rows))
    docs = []
    for key, piece in pieces.items():
        doc = Mock(id=key)
        doc.to_dict.return_value = {'owner_id': 'test', **piece}
        docs.append(doc)
    client.get_all.return_value = docs
    parser = ops.build_parser()
    args = parser.parse_args(['--ticket', 't', '--actor', 'a', '--reason', 'r', 'uploads', 'status', uid])
    record = ActionRecord('action')
    ctx = ActionContext('t', 'a', 'r', 'x', apply=apply)
    return args.handler(args, ctx, record), record.summary


def processing(*keys):
    return {
        'status': 'processing',
        'created_at': NOW,
        'batch_pipeline': {'namespace': 'batch_pipeline_prod', 'segment_ids': list(keys)},
    }


def test_each_receipt_counts_once_with_dates(monkeypatch):
    older = NOW - timedelta(days=3)
    rows = [
        {'status': 'completed', 'created_at': older},
        {'status': 'completed', 'created_at': NOW},
        {'status': 'owner_cancelled', 'created_at': NOW + timedelta(days=3)},
        processing('p1', 'p2'),
        processing('p3'),
        processing('p4'),
        processing('p5'),
        processing('foreign'),
        processing('missing'),
        processing('erased'),
    ]
    pieces = {
        'p1': GATED,
        'p2': {'state': 'committed'},
        'p3': {'state': 'allowance_held'},
        'p4': {'state': 'dead'},
        'p5': {**GATED, 'fresh_capture': True},
        'foreign': {**GATED, 'owner_id': 'someone-else'},
        'erased': {**GATED, 'audio_erased_at': 42},
    }
    result, audit = invoke(monkeypatch, rows, pieces)
    assert result['total'] == 9
    assert result['newest'] == NOW.isoformat()
    assert result['uploads']['finished'] == {'oldest': older.isoformat(), 'newest': NOW.isoformat(), 'count': 2}
    assert audit == {
        'finished': 2,
        'waiting_at_gate': 1,
        'held': 1,
        'failed': 1,
        'processing': 1,
        'unknown': 3,
        'truncated': False,
        'pieces_capped': False,
    }
    assert 'p1' not in str(result) and 'someone-else' not in str(result)


def test_an_upload_its_owner_partly_deleted_is_not_listed_as_active(monkeypatch):
    """Its receipt keeps the status of the recordings that stayed, so the query has to ask for the request too."""
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    stored = [processing('p1'), {**processing('p2'), OWNER_CANCEL_REQUESTED_FIELD: 5.0}]

    class Ledger:
        def collection(self, *_):
            return self

        document = limit = collection

        def select(self, fields):
            self.top = {field.split('.')[0] for field in fields}
            return self

        def stream(self):
            for row in stored:
                chosen = {key: value for key, value in row.items() if key in self.top}
                yield Mock(create_time=NOW, to_dict=Mock(return_value=chosen))

    rows = list(uploads._receipts(Ledger(), 'test'))
    result, _ = invoke(monkeypatch, rows, {'p1': GATED, 'p2': GATED})
    assert result['total'] == 1


def test_empty_and_bounded(monkeypatch):
    assert invoke(monkeypatch, [], {})[0]['newest'] is None
    monkeypatch.setattr(uploads, 'MAX_UPLOADS', 1)
    monkeypatch.setattr(uploads, 'MAX_PIECES', 0)
    result, audit = invoke(monkeypatch, [processing('one'), processing('two')], {})
    assert result['truncated'] and result['pieces_capped'] and result['newest'] is None
    assert audit['unknown'] == 1 and result['total'] == 1


@pytest.mark.parametrize('uid,apply', [('a/b', False), (' ', False), ('test', True)])
def test_reject_bad_scope_or_writes(monkeypatch, uid, apply):
    with pytest.raises(ValueError):
        invoke(monkeypatch, [], {}, uid, apply)


def test_legacy_times_and_completed_siblings():
    older = NOW - timedelta(days=1)
    for value in [NOW, NOW.timestamp(), NOW.replace(tzinfo=None)]:
        assert uploads._created(value, older) == NOW
    for value in [None, False, float('nan'), float('inf'), 'invalid']:
        assert uploads._created(value, older) == older
    assert uploads._classify(processing('x'), ['x'], {'x': {'state': 'committed'}}) == 'processing'
    assert uploads._classify({'status': 'partial'}, [], {}) == 'held'
