"""Build Home rows for a silent Finish or a recoverable missing transcript."""

from uuid import NAMESPACE_URL, uuid5

from database.conversation_disclosure import (
    NO_SPEECH_TITLE,
    TRANSCRIPT_UNAVAILABLE_OVERVIEW,
    TRANSCRIPT_UNAVAILABLE_TITLE,
)
from database.go_conversation_purge import stored_cloud_sync
from utils.conversations.deterministic_minimum import fallback_title, first_sentence, truncate_on_word_boundary
from utils.conversations.v3 import outline, planner, policy
from utils.conversations.v3.live import FINISH_WINDOW_FIELD


def rows_for_sources(uid, recordings, existing, planned):
    """A sealed Finish with no transcript still owns a Home row and its deletion span."""
    covered = {rid for row in planned for rid in row.get('v3_recording_ids', ())}
    rows = []
    for rid, source in recordings.items():
        unavailable = policy.unavailable_finish(source) and not source.get('has_content')
        if (
            rid in covered
            or not policy.builder_eligible(source)
            or (source.get('v3_transcript_unavailable') and not unavailable)
            or (not unavailable and source.get('v3_manual_end') is not True)
            or source.get('status') != 'completed'
            or source.get('transcript_segments')
            or (
                not unavailable
                and policy.awaiting_batch_transcript(source)
                and not source.get('v3_manual_finish_empty')
                and not policy.native_manual_binding(source)
            )
            or source.get('deleted_spans')
            or source.get('is_locked')
            or not source.get('finished_at')
        ):
            continue
        binding = policy.native_manual_binding(source)
        if policy.NATIVE_MANUAL_READY in source and not binding:
            continue
        purpose = 'v3-transcript-unavailable' if unavailable else 'v3-silent-finish'
        cid = source.get(FINISH_WINDOW_FIELD) or str(uuid5(NAMESPACE_URL, f'{purpose}:{uid}:{rid}'))
        prior = _claimed_notice(rid, source, existing)
        if prior:
            if (not unavailable and not (binding or source.get('v3_manual_finish_empty'))) or source.get('has_content'):
                continue
            cid = prior['id']
        elif cid in existing or source.get('claims'):
            continue
        start, end = source['started_at'], source['finished_at']
        if end < start:
            continue
        pieces, files = (
            planner.recording_audio(rid, source, start, end, [(start, end)], {}) if unavailable else ([], [])
        )
        if prior:
            refreshed = _refresh_notice(prior, source, rid, unavailable, binding, pieces, files)
            if refreshed:
                rows.append(refreshed)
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
                **(
                    {
                        'structured': {
                            'title': TRANSCRIPT_UNAVAILABLE_TITLE,
                            'overview': TRANSCRIPT_UNAVAILABLE_OVERVIEW,
                        },
                        'v3_transcript_unavailable': True,
                        'v3_transcript_unavailable_revision': source['record_upload_revision'],
                    }
                    if unavailable
                    else {'structured': {'title': NO_SPEECH_TITLE}}
                ),
                'transcript_segments': [],
                'recording_pieces': pieces,
                **({'audio_files': files} if files else {}),
                'v3_recording_ids': [rid],
                '_v3_claims': {rid: [{'start': start, 'end': end}]},
                'discarded': False,
                'terminal_no_derived_effects': True,
                'sync_content_revision': 1,
                **({policy.NATIVE_MANUAL_BINDING: binding} if binding else {}),
            }
        )
    return rows


def mark_recovered_sources(recordings, existing):
    """A later upload can replace the seal and the marker. Its published claim still identifies the card."""
    recovery_cards = {
        cid: row['v3_recording_ids'][0]
        for cid, row in existing.items()
        if (row.get('v3_transcript_unavailable') is True or row.get('v3_recovered_transcript') is True)
        and len(row.get('v3_recording_ids') or ()) == 1
        and not any(row.get(key) for key in ('deleted', 'discarded', 'is_locked'))
    }
    for rid, source in recordings.items():
        source.pop('_v3_recovery_owners', None)
        if not recovery_cards and not source.get('v3_transcript_unavailable'):
            continue
        if not source.get('transcript_segments') or not policy.builder_eligible(source):
            continue
        if policy.unavailable_finish(source) or any(
            recovery_cards.get(claim.get('conversation_id')) == rid for claim in source.get('claims') or ()
        ):
            source['_v3_recovering_text'] = True
            source['_v3_exact_capture_input'] = True
            owners = _recovery_owners(rid, source, existing)
            if owners:
                source['_v3_recovery_owners'] = owners


def _recovery_owners(rid, source, existing):
    """A recovered card can own disjoint spans. Validate each card against its own bounds."""
    by_card = {}
    for claim in source.get('claims') or ():
        by_card.setdefault(claim.get('conversation_id'), []).append(claim)
    return tuple(
        cid for cid, claims in by_card.items() if _claimed_card(rid, source, existing, claims, recovering=True)
    )


def recovered_text(lines, recordings):
    rid = lines[0]['conversation_id']
    return recordings[rid].get('_v3_recovering_text') and all(line['conversation_id'] == rid for line in lines)


def _claimed_notice(rid, source, existing):
    """Only the sole reciprocal claim identifies the old placeholder."""
    claims = source.get('claims') or ()
    if len(claims) == 1:
        return _claimed_card(rid, source, existing, claims, recovering=False)
    return None


def _claimed_card(rid, source, existing, claims, *, recovering):
    if source.get('sync_merged_from') or (not recovering and source.get('deleted_spans')):
        return None
    if any(not c.get('start') or not c.get('end') or c['start'] > c['end'] for c in claims):
        return None
    start = min(c['start'] for c in claims)
    end = max(c['end'] for c in claims)
    cid = claims[0].get('conversation_id')
    prior = existing.get(cid)
    if not prior:
        return None
    recovered = recovering and prior.get('v3_recovered_transcript') is True and prior.get('transcript_segments')
    if (
        prior.get('id') != cid
        or prior.get('v3_derived') is not True
        or source.get('sync_merged_into')
        or not (recovered or (prior.get('v3_transcript_unavailable') is True and not prior.get('transcript_segments')))
        or prior.get('v3_recording_ids') != [rid]
        or not prior.get('terminal_no_derived_effects')
        or any(prior.get(k) for k in ('deleted', 'discarded', 'is_locked', '_v3_protected'))
        or (prior.get(planner.CUT_FIELD) and not (recovered and planner.ended_by_owner(prior)))
        or planner.crosses_deleted(source, start, end)
        or not source.get('finished_at')
        or not source.get('started_at')
        or start != prior.get('started_at')
        or source['started_at'] > start
        or (not recovering and source['started_at'] != start)
        or end != prior.get('finished_at')
        or end > source['finished_at']
        or any(
            prior.get(k)
            for k in (
                'sync_merged_into',
                'sync_merged_from',
                'deleted_spans',
                'v3_audio_purge_pending',
                'v3_audio_erased',
            )
        )
    ):
        return None
    return prior


def _refresh_notice(prior, source, rid, unavailable, binding, pieces, files):
    """Reuse the claim when audio arrives or the worker resolves a new seal without text."""
    if prior.get('user_title') or prior.get('user_overview') or prior.get('v3_notes_written'):
        return None
    row = dict(prior)
    row['finished_at'] = source['finished_at']
    if unavailable:
        row['v3_transcript_unavailable_revision'] = source['record_upload_revision']
        if files:
            row.update(recording_pieces=pieces, audio_files=files)
    else:
        row.pop('v3_transcript_unavailable', None)
        row.pop('v3_transcript_unavailable_revision', None)
        row['structured'] = {'title': NO_SPEECH_TITLE}
        if binding:
            row[policy.NATIVE_MANUAL_BINDING] = binding
    if row == prior:
        return None
    row['_v3_claims'] = {rid: [{'start': source['started_at'], 'end': source['finished_at']}]}
    row['sync_content_revision'] = int(prior.get('sync_content_revision') or 0) + 1
    return row


def recovery_outline(group, tz):
    """Keep the outline local. Ownership can still restore a published title before the final write."""
    for line in group['lines']:
        line['_v3_recovery_zone'] = getattr(tz, 'key', None)
    return outline.fallback(group)


def _recovered_title(row, window):
    # Only echo words visible on this card. A short exact echo would classify it as noise on Home.
    text = str(row['transcript_segments'][0].get('text') or '')
    title = ' '.join(text.split()[:7])
    if len(text.split()) <= 7 or title == truncate_on_word_boundary(first_sentence(text)):
        return fallback_title(row['started_at'], tz_name=window['lines'][0].get('_v3_recovery_zone'))
    return title


def finish_with_text(row, prior, window):
    """Keep the planner's transcript, audio and edits. The repair owes no paid summary or notification."""
    if not prior or prior.get('v3_transcript_unavailable'):
        row['terminal_no_derived_effects'] = True
        row['v3_recovered_transcript'] = True
        row.pop('v3_transcript_unavailable', None)
        row.pop('v3_transcript_unavailable_revision', None)
        notes = row['structured']
        if not row.get('user_title'):
            notes['title'] = _recovered_title(row, window)
        if notes.get('overview') == TRANSCRIPT_UNAVAILABLE_OVERVIEW and not row.get('user_overview'):
            notes['overview'] = ''
    elif (
        prior.get('v3_recovered_transcript')
        and not any(prior.get(k) for k in ('user_title', 'v3_notes_written'))
        and prior.get('transcript_segments')
        and prior['transcript_segments'][0].get('text') != row['transcript_segments'][0].get('text')
        and prior.get('structured', {}).get('title') == _recovered_title(prior, window)
    ):
        row['structured']['title'] = _recovered_title(row, window)
    row.update(
        status='completed',
        tile_state='done',
        v3_process_pending=False,
        v3_unopened=False,
        summary_retryable=False,
        summary_due_at=None,
    )
