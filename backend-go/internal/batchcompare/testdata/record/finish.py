"""Regenerate alongside generate.py using the same synthetic recording and clock."""

from types import SimpleNamespace
from unittest.mock import Mock, patch
import json
import socket

from generate import AT, HERE, NOW, OWNER, TARGET

from database import batch_pipeline_native_finish as finish
from utils.conversations.v3 import silent_finish


def cases():
    stop = {'job_id': 'job', 'revision': 1, 'finished_at': NOW}
    base = dict(id=TARGET, recording=True, record_lane_owner='batch_live_v1', status='completed',
                record_audio_closed=True, private_cloud_sync_enabled=True, data_protection_level='standard',
                started_at=NOW.replace(minute=0), finished_at=NOW, record_sealed_at=float(AT), record_upload_revision=7, record_projection_revision=1,
                finalization_job_id='job', finalization_revision=1, v3_manual_end_requested=True)
    window = dict(v3_derived=True, status='in_progress', tile_state='live', finished_at=NOW,
                  v3_recording_ids=[TARGET])
    session = SimpleNamespace(job={'record_input_upload_revision': 7})
    rows = []
    for kind, fields in [('stop', dict(v3_native_manual_stop=stop)), ('record', dict(v3_finish_no_pointer_recording=True)),
                         ('window', dict(v3_finish_no_pointer_window_id='live'))]:
        for silent in (True, False):
            for name, changes in [('ready', {}), ('locked', dict(is_locked=True)), ('deleted', dict(deleted=True)),
                                  ('discarded', dict(discarded=True)), ('merged', dict(sync_merged_into='other')),
                                  ('changed', dict(record_upload_revision=8)), ('already', dict(v3_manual_end=True)),
                                  ('partial', dict(record_audio_partial=True)), ('failed', dict(record_upload_failed=True)),
                                  ('pending', dict(v3_pending_since=NOW.replace(year=2022)))]:
                row = {**base, **fields, **changes}
                collection = Mock()
                collection.document.return_value.get.return_value.to_dict.return_value = window
                expected = finish.ready_patch(row, 7, float(AT), NOW.timestamp()) or finish.requested_finish_patch(
                    None, collection, TARGET, row, silent, session, NOW.timestamp()
                )
                if silent and expected.get('v3_manual_end'):
                    [card] = silent_finish.rows_for_sources(OWNER, {TARGET: {**row, **expected}}, {}, [])
                    assert card['structured']['title'] == 'No speech detected' and not card['home_hidden']
                rows.append(dict(name=f'{kind}-{name}-{"silent" if silent else "speech"}', silent=silent,
                                 fields={**fields, **changes}, expected=expected))
    row = {**base, 'v3_finish_no_pointer_window_id': 'live'}
    collection.document.return_value.get.return_value.to_dict.return_value = {**window, 'is_locked': True}
    expected = finish.requested_finish_patch(None, collection, TARGET, row, True, session, NOW.timestamp())
    rows.append(dict(name='locked-window', silent=True, fields={'v3_finish_no_pointer_window_id': 'live'},
                     locked=True, expected=expected))
    return dict(base=base, window=window, cases=rows)


if __name__ == '__main__':
    with patch.object(socket.socket, 'connect', side_effect=AssertionError('network forbidden')):
        data = cases()
    (HERE / 'finish.json').write_text(json.dumps(data, default=lambda d: d.isoformat(), sort_keys=True, indent=2) + '\n')
