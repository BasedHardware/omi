"""Creation-time choice of the recording sealer. Dark by default.

Go sees the same settings in backend-go/cmd/listend/seal_owner.go. Both sides
read listenbatch/testdata/seal_owner.json so they select the same owners.
"""

import os
import re
from collections.abc import Mapping

from config.capture_retention import RETAINED_AT
from config.policy import cohort_bucket
from config.refactor_modes import default_off, default_on

FIELD = 'record_seal_engine'
COHORT_SALT = 'go_record_seal_owner_v1'


def percent() -> int:
    """The sealer and its facts must be on too: without them nothing would close a marked recording."""
    if not (
        default_off('GO_RECORD_SEAL_OWNER_ENABLED')
        and default_on('GO_RECORD_SEAL')
        and default_on('GO_RECORDING_SHADOW')
    ):
        return 0
    raw = os.getenv('GO_RECORD_SEAL_OWNER_PERCENT', '').strip()
    value = int(raw) if re.fullmatch('[0-9]{1,3}', raw) else 0
    return value if value <= 100 else 0


def selected(uid: str) -> bool:
    share = percent()
    return bool(uid and share and cohort_bucket(uid, COHORT_SALT) < share)


def sealable(row: Mapping) -> bool:
    """Everything pushdrecord.decideDue and registerDue refuse, read from a row about to be created."""
    return (
        row.get('record_lane_owner') == 'batch_live_v1'
        and row.get('status') == 'in_progress'
        and row.get('private_cloud_sync_enabled') is True
        and row.get('data_protection_level') in {None, 'standard', 'enhanced'}
        and row.get(RETAINED_AT) is None
        and not any(
            row.get(key)
            for key in (
                'uses_custom_stt',
                'deleted',
                'is_deleted',
                'discarded',
                'is_locked',
                'sync_merged_into',
                'deleted_spans',
                'record_audio_partial',
                'record_upload_failed',
            )
        )
    )


def go_owns(row: Mapping | None) -> bool:
    """Go's turn starts with the first registered upload. Before that it has nothing to seal from."""
    return bool(row) and row.get(FIELD) == 'go' and bool(row.get('record_upload_revision'))


def go_unsealed(row: Mapping | None) -> bool:
    """Go still owes this recording a seal."""
    return row is not None and go_owns(row) and row.get('record_audio_closed') is not True
