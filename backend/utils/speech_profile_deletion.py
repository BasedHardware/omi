"""What a deleted voice sample or a deleted conversation takes out of the people taught from it."""

from collections.abc import Iterable
from typing import Optional

from database._client import get_firestore_client
from database.person_aliases import list_people
from database.users import invalidate_person_speech_profile
from utils.other.storage import VoiceSampleHeld, delete_speech_profile_blob
from utils.speakers.person_pool import POOL_KEY, held_from, retract_profile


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
    merge_sources: Iterable[str] = (),
    merge_ancestors: Iterable[str] = (),
    retain: bool = False,
) -> None:
    """Forget every person's sample cut from these conversations: its audio, its words and its voiceprint.

    ``conversation_ids`` go with this delete. ``merge_sources`` were merged by hand into the deleted one and
    ``merge_ancestors`` are all that those had absorbed. While a merge is running its sources can still come
    back, so a sample cut from such a source stays, and so does every ancestor's.

    A sample is the deleted speech itself, and the app plays it. Samples from other conversations stay.

    ``retain`` is for an account under a legal hold. The samples leave the person, so nothing shows, plays or
    matches them, but the person's row keeps them and no file is touched. The delete after the hold erases them.
    A sample whose file only storage holds is hidden and kept the same way, and the delete goes on.
    """
    own_ids, merge_sources = dict.fromkeys(conversation_ids), list(merge_sources)
    merged_ids = [i for i in dict.fromkeys([*merge_sources, *merge_ancestors]) if i not in own_ids]
    client = get_firestore_client()
    coming_back: Optional[set[str]] = None
    for person in list_people(client, uid, include_dismissed=True):
        for conversation_id in (*own_ids, *merged_ids):
            segment_ids = teaching_segment_ids_for_deleted_sample(person, conversation_id)
            held = [] if retain else held_from(person, conversation_id)
            if not segment_ids and not held:
                continue
            if conversation_id not in own_ids:
                if coming_back is None:
                    coming_back = {i for i in merge_sources if _keeps_its_own_row(client, uid, i)}
                if conversation_id in coming_back or (coming_back and conversation_id not in merge_sources):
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
