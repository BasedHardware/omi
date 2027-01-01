import json
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from scripts import backstamp_gateway_attempts as script


def doc(key, **fields):
    snap = MagicMock(id=key, create_time=datetime.now(timezone.utc))
    snap.to_dict.return_value = {'attempt_id': key, **fields}
    return snap


def test_dry_run_skips_claims_stamped_and_unknown_rows(capsys):
    db = MagicMock()
    page = db.collection.return_value.select.return_value.order_by.return_value.limit.return_value
    page.stream.return_value = [
        doc('normal'),
        doc('notes_v2_op'),
        doc('other', claim_token='x'),
        doc('old', ledger_expires_at=None),
        doc('unknown', attempt_id=None),
        doc('claim', expires_at=123),
    ]
    script.run(db, limit=10)
    result = json.loads(capsys.readouterr().out)
    assert result['scanned'] == 6 and result['eligible'] == 1 and result['eof']
    db.batch.assert_not_called()


def test_resume_fenced_and_capped(capsys):
    db = MagicMock()
    query = db.collection.return_value.select.return_value.order_by.return_value
    snap = doc('next')
    page = query.start_after.return_value
    page.limit.return_value.stream.return_value = [snap]
    script.run(db, limit=10, after='previous', apply=True, prior_writes=script.MAX_WRITES - 1)
    page.limit.assert_called_once_with(1)
    db.write_option.assert_called_once_with(last_update_time=snap.update_time)
    db.batch.return_value.update.assert_called_once_with(
        snap.reference, {script.FIELD: snap.create_time + timedelta(days=30)}, option=db.write_option.return_value
    )
    db.batch.return_value.commit.assert_called_once()
    result = json.loads(capsys.readouterr().out)
    assert result['after'] == 'next' and result['cumulative_writes'] == script.MAX_WRITES and not result['eof']


def test_failed_commit_does_not_advance(capsys):
    db = MagicMock()
    query = db.collection.return_value.select.return_value.order_by.return_value
    query.limit.return_value.stream.return_value = [doc('next')]
    db.batch.return_value.commit.side_effect = RuntimeError
    with pytest.raises(RuntimeError):
        script.run(db, limit=1, apply=True)
    assert json.loads(capsys.readouterr().out)['after'] == ''
    with pytest.raises(ValueError):
        script.run(db, limit=script.MAX_ROWS + 1)
