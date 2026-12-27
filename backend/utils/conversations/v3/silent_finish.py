"""Build a terminal Home row only for the validated source of a silent manual Finish."""

from uuid import NAMESPACE_URL, uuid5

from database.conversation_disclosure import NO_SPEECH_TITLE
from database.conversations_v3_deleted_time import LINES
from database.go_conversation_purge import stored_cloud_sync
from utils.conversations.v3 import policy
from utils.conversations.v3.live import FINISH_WINDOW_FIELD


def rows_for_sources(uid, recordings, existing, planned):
    """A sealed Finish with no transcript still owns a Home row and its deletion span."""
    covered = {rid for row in planned for rid in row.get('v3_recording_ids', ())}
    rows = []
    for rid, source in recordings.items():
        if (
            rid in covered
            or not policy.builder_eligible(source)
            or source.get('v3_manual_end') is not True
            or source.get('status') != 'completed'
            or source.get('transcript_segments')
            or (
                policy.awaiting_batch_transcript(source)
                and not source.get('v3_manual_finish_empty')
                and not policy.native_manual_binding(source)
            )
            or source.get('deleted_spans')
            or source.get(LINES)  # it has speech, of a deleted conversation
            or source.get('is_locked')
            or not source.get('finished_at')
        ):
            continue
        binding = policy.native_manual_binding(source)
        if policy.NATIVE_MANUAL_READY in source and not binding:
            continue
        cid = source.get(FINISH_WINDOW_FIELD) or str(uuid5(NAMESPACE_URL, f'v3-silent-finish:{uid}:{rid}'))
        prior = existing.get(cid)
        if prior or source.get('claims'):
            continue
        start, end = source['started_at'], source['finished_at']
        if end < start:
            continue
        rows.append(
            {
                'id': cid,
                'created_at': start,
                'started_at': start,
                'finished_at': end,
                'source': source.get('source') or 'omi',
                'status': 'completed',
                'tile_state': 'done',
                'data_protection_level': source.get('data_protection_level') or 'standard',
                **stored_cloud_sync(source),
                **(
                    {'capture_time_trust': 'untrusted', 'clock': 'imported'}
                    if source.get('capture_time_trust') == 'untrusted'
                    else {}
                ),
                **(
                    {'sync_clock_run': source['sync_clock_run']}
                    if isinstance(source.get('sync_clock_run'), str) and source.get('sync_clock_run')
                    else {}
                ),
                'v3_derived': True,
                'manual_end': True,
                'home_hidden': False,
                'home_hidden_reason': 'manual_end',
                'kind': 'conversation',
                'structured': {'title': NO_SPEECH_TITLE},
                'transcript_segments': [],
                'recording_pieces': [],
                'v3_recording_ids': [rid],
                '_v3_claims': {rid: [{'start': start, 'end': end}]},
                'discarded': False,
                'terminal_no_derived_effects': True,
                'sync_content_revision': 1,
                **({policy.NATIVE_MANUAL_BINDING: binding} if binding else {}),
            }
        )
    return rows
