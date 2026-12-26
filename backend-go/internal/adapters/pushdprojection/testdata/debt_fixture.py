"""Python's side of the projection-debt contract on the local Firestore emulator.

debt_fixture.py PROJECT PHASE UID CID [VERSION]; the Go test drives the phases.
"""

import os
from pathlib import Path
import sys

assert sys.version_info[:2] == (3, 11)
assert os.environ.get('FIRESTORE_EMULATOR_HOST')
sys.path.insert(0, str(Path(__file__).resolve().parents[5] / 'backend'))

from google.api_core.datetime_helpers import DatetimeWithNanoseconds
from google.cloud import firestore
from database.record_projection_rebuild import (
    KIND,
    mark_many,
    marker_ref,
    pending_version,
    retire_observed,
    retire_stale,
)

project, phase, uid, cid, *rest = sys.argv[1:]
assert project.startswith('demo-')
client = firestore.Client(project=project)

if phase == 'mark':
    mark_many(uid, [cid], firestore_client=client)
elif phase == 'observe':
    # A rebuild's first step: the version it may later retire.
    version = pending_version(uid, cid, firestore_client=client)
    assert version is not None
    fields = marker_ref(client, uid, cid).get().to_dict()
    assert set(fields) == {'kind', 'owner_id', 'conversation_id', 'requested_at'}, fields
    assert (fields['kind'], fields['owner_id'], fields['conversation_id']) == (KIND, uid, cid)
    print(version.rfc3339())
elif phase == 'retire_old':
    observed = DatetimeWithNanoseconds.from_rfc3339(rest[0])
    assert retire_observed(uid, cid, observed_update_time=observed, firestore_client=client) is False
    assert retire_stale(uid, cid, observed_update_time=observed, firestore_client=client) == 'changed'
    current = pending_version(uid, cid, firestore_client=client)
    assert current is not None and current != observed
elif phase == 'retire_current':
    # The same retire succeeds against the version it now observes.
    current = pending_version(uid, cid, firestore_client=client)
    assert retire_stale(uid, cid, observed_update_time=current, firestore_client=client) == 'retired_no_objects'
    assert pending_version(uid, cid, firestore_client=client) is None
else:
    raise AssertionError(phase)
