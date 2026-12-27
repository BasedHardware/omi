"""What a deleted voice sample or a deleted conversation takes out of the people taught from it."""

from collections.abc import Iterable
from functools import cache
from typing import Optional

from google.cloud import firestore
from prometheus_client import Counter

from database import conversation_tombstones, merged_sources, voice_profiles
from database._client import get_firestore_client
from database.conversation_batch_purge_jobs import erasure_job_ref
from database.person_aliases import list_people
from database.users import invalidate_person_speech_profile
from utils.other.storage import VoiceSampleHeld, delete_speech_profile_blob
from utils.speakers.person_pool import POOL_KEY, held_from, retract_profile

SOURCE_CHECKS_PER_PASS = 8
UNDECIDED = Counter(
    'omi_voice_sample_source_undecided_total', 'Voice sample sources awaiting a living conversation check'
)


def teaching_segment_ids_for_deleted_sample(person: Optional[dict], conversation_id: str) -> list[str]:
    """Segment ids whose teaching profile should be dropped with this sample.

    Deleting the audio blob alone leaves the stored embedding in place, so the
    next tagged segment never replaces the profile (#5084).
    """
    if not person or not conversation_id:
        return []
    if person.get('person_voice_confirmations') is not None:
        entries = [
            *person['person_voice_confirmations'],
            {'source': (person.get('person_voice_base') or {}).get('source') or {}},
        ]
        return [
            str(sid)
            for entry in entries
            if entry.get('source', {}).get('conversation_id') == conversation_id
            for sid in entry['source'].get('segment_ids') or []
            if sid
        ]
    source = person.get('speech_sample_source') or {}
    if source.get('conversation_id') != conversation_id:
        return []
    return [str(segment_id) for segment_id in source.get('segment_ids') or [] if segment_id]


def has_voice_samples_taught_from(uid: str, conversation_id: str) -> bool:
    people = list_people(get_firestore_client(), uid, include_dismissed=True)
    return any(teaching_segment_ids_for_deleted_sample(person, conversation_id) for person in people)


def _keeps_its_own_row(client, uid: str, conversation_id: str) -> bool:
    """Whether a merged conversation can still come back: its merge is running and has not taken it over."""
    ref = client.collection('users').document(uid).collection('conversations').document(conversation_id)
    row = ref.get(field_paths=['deleted', 'transcript_corrections_moved_to']).to_dict()
    return row is not None and not row.get('deleted') and not row.get('transcript_corrections_moved_to')


def delete_voice_samples_taught_from(
    uid: str,
    conversation_ids: Iterable[str],
    *,
    recordings: Iterable[str] = (),
    merge_sources: Iterable[str] = (),
    merge_ancestors: Iterable[str] = (),
    retain: bool = False,
) -> None:
    """Forget every person's sample cut from these conversations: its audio, its words and its voiceprint.

    ``conversation_ids`` go with this delete. ``merge_sources`` were merged by hand into the deleted one and
    ``merge_ancestors`` are all that those had absorbed. While a merge is running its sources can still come
    back, so a sample cut from such a source stays, and so does every ancestor's.

    The first id is the row being deleted. Resolve each recording or owner source once, and only if a sample
    names it. A living conversation keeps the sample. An uncertain source stays on the delete record for the runner.

    ``retain`` is for an account under a legal hold. The samples leave the person, so nothing shows, plays or
    matches them, but the person's row keeps them and no file is touched. The delete after the hold erases them.
    A sample whose file only storage holds is hidden and kept the same way, and the delete goes on.
    """
    own_ids, merge_sources = dict.fromkeys(conversation_ids), list(merge_sources)
    if not own_ids:
        return
    target = next(iter(own_ids))
    client = get_firestore_client()
    user = client.collection('users').document(uid)
    marker = user.collection(conversation_tombstones.COLLECTION).document(target)
    mark = marker.get().to_dict() or {}
    previous = mark.get('voice_pending') or []
    recording_ids = set()
    owner_sources = set()
    if mark.get('voice_sources') is True:
        keys = ['owner_voice_confirmations', 'held_owner_voice_confirmations']
        data = user.get(field_paths=keys).to_dict() or {}
        owner_sources = {
            entry['conversation_id'] for key in keys for entry in data.get(key) or [] if entry.get('conversation_id')
        }
        recording_ids = (set(recordings) | set(previous)) - own_ids.keys()
    own_ids.update(dict.fromkeys(sorted(recording_ids)))
    merged_ids = [i for i in dict.fromkeys([*merge_sources, *merge_ancestors]) if i not in own_ids]
    coming_back: Optional[set[str]] = None
    pending = []
    checked = 0

    @cache
    def taken_over(source: str) -> bool:
        nonlocal coming_back
        if source in own_ids:
            return True
        if coming_back is None:
            coming_back = {i for i in merge_sources if _keeps_its_own_row(client, uid, i)}
        return not coming_back or (source in merge_sources and source not in coming_back)

    @cache
    def exclusive(source: str) -> bool:
        nonlocal checked
        if checked >= SOURCE_CHECKS_PER_PASS:
            pending.append(source)
            return False
        checked += 1
        try:
            # Claims can precede a card's listing. Its own claim remains during a hold.
            recording = (
                user.collection('conversations')
                .document(source)
                .get(field_paths=['claims', 'v3_backfill_run', 'status', 'v3_pending'])
                .to_dict()
                or {}
            )
            if recording.get('v3_backfill_run') and source in recording_ids:
                return False
            if any(c['conversation_id'] != target for c in recording.get('claims') or []):
                return False
            if source in recording_ids and (recording.get('v3_pending') or recording.get('status') == 'in_progress'):
                raise conversation_tombstones.SourcesUndecided('the recording can still get a conversation')
            return not merged_sources.listed_by_a_living(client, uid, source, target)
        except Exception:
            UNDECIDED.inc()
            pending.append(source)
            return False

    sources = {i for i in (*own_ids, *merged_ids) if i in owner_sources and taken_over(i) and exclusive(i)}
    if sources:
        voice_profiles.retract_owner_samples(client, uid, sources, retain=retain)

    for person in list_people(client, uid, include_dismissed=True):
        for conversation_id in (*own_ids, *merged_ids):
            segment_ids = teaching_segment_ids_for_deleted_sample(person, conversation_id)
            held = [] if retain else held_from(person, conversation_id)
            if not segment_ids and not held:
                continue
            if not taken_over(conversation_id) or (conversation_id in recording_ids and not exclusive(conversation_id)):
                continue
            if retain:
                invalidate_person_speech_profile(uid, person['id'], conversation_id, segment_ids, retain=True)
                continue
            paths = (person.get('speech_samples') or []) if segment_ids else []
            if person.get(POOL_KEY) is not None:
                paths = retract_profile(person, [conversation_id], segment_ids)[1]
            paths = [*paths, *(path for sample in held for path in sample['samples'])]
            # Files first: a retry finds them only while the person still names them.
            try:
                for path in paths:
                    delete_speech_profile_blob(path)
            except VoiceSampleHeld:
                invalidate_person_speech_profile(uid, person['id'], conversation_id, segment_ids, retain=True)
                continue
            for path in invalidate_person_speech_profile(uid, person['id'], conversation_id, segment_ids):
                if path not in paths:
                    delete_speech_profile_blob(path)

    if not retain and (pending or previous):
        # The row can go. Preserve only unresolved source keys and prevent the response-time
        # audio purge from settling the whole obligation before the runner sees them.
        batch = client.batch()
        batch.update(marker, {'voice_pending': pending or firestore.DELETE_FIELD})
        if pending:
            batch.update(erasure_job_ref(client, uid, target), {'audio_purge_revision': None})
        batch.commit()
