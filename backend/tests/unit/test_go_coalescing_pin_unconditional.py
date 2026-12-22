"""A hold behind a Go pin is refused whatever the Record WAL flag says (Dec 17 custody conflict, SCA-10339)."""

import pytest

from database import batch_pipeline_coalescing as rows
from tests.unit.test_batch_upload_coalescing import member, store

X = 'a' * 64
PINNED = {'batch_engine': 'to_go', 'batch_engine_epoch': 1, 'go_batch_external': True}


@pytest.mark.parametrize('route', ['off', 'on', ''])
@pytest.mark.parametrize('engine', ['to_go', 'to_python'])
def test_hold_behind_go_pin(monkeypatch, route, engine):
    monkeypatch.setenv('GO_BATCH_RECORD_WAL_ROUTE', route)
    s = store()
    s.rows['owners', 'owner-hash'] = {**PINNED, 'batch_engine': engine}
    result = rows.enqueue(s, member(X), 'key', 10)
    assert result == 'wait' and not s.rows.get(('content', f'owner/{X}'))
