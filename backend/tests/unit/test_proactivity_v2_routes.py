from uuid import uuid4

import pytest
from pydantic import ValidationError

from models.proactivity import ProactivityOutcomeRequest


def test_outcome_wire_rejects_null_server_and_unknown_fields():
    body = dict(event_id=str(uuid4()), action='opened', surface='ios', channel='feed')
    assert ProactivityOutcomeRequest(**body).action == 'opened'
    for patch in [{'channel': None}, {'surface': 'server'}, {'cost': 0}, {'uid': 'another'}]:
        with pytest.raises(ValidationError):
            ProactivityOutcomeRequest(**dict(body, **patch))
