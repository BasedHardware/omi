import asyncio
from unittest.mock import MagicMock
import pytest
from database.batch_engine_pin import EnginePin
from tests.unit.test_go_intake_pause import OPEN, clock, pinned, serving  # noqa: F401


from utils.batch_pipeline import go_session_intake

UID = 'synthetic-uid'  # the router fixture's signed-in owner


PARKED = EnginePin('to_python', 4)


@pytest.mark.parametrize('read', ['admission_pin', 'record_upload_pin'])
def test_a_deleted_target_is_never_reported_as_parked(monkeypatch, clock, read):
    serving(monkeypatch, clock, percent=0.0, intake=OPEN)
    blocked = go_session_intake.BatchPrivacyBlocked('conversation_deleted')
    pinned(monkeypatch, PARKED, MagicMock(side_effect=blocked))
    with pytest.raises(go_session_intake.BatchPrivacyBlocked):
        asyncio.run(getattr(go_session_intake, read)(UID, store=object(), record_owner='batch_live_v1'))
