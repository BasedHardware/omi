"""What a deleted voice sample or a deleted conversation takes out of the people taught from it."""

from collections.abc import Iterable
from typing import Optional

from database._client import get_firestore_client
from database.person_aliases import list_people
from database.users import invalidate_person_speech_profile
from utils.other.storage import delete_speech_profile_blob
from utils.speakers.person_pool import POOL_KEY, retract_profile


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


def delete_voice_samples_taught_from(uid: str, conversation_ids: Iterable[str]) -> None:
    """Forget every person's sample cut from these conversations: its audio, its words and its voiceprint.

    A sample is the deleted speech itself, and the app plays it. Samples from other conversations stay.
    """
    source_ids = list(dict.fromkeys(conversation_ids))
    for person in list_people(get_firestore_client(), uid, include_dismissed=True):
        for conversation_id in source_ids:
            segment_ids = teaching_segment_ids_for_deleted_sample(person, conversation_id)
            if not segment_ids:
                continue
            paths = person.get('speech_samples') or []
            if person.get(POOL_KEY) is not None:
                paths = retract_profile(person, [conversation_id], segment_ids)[1]
            # Files first: a retry finds them only while the person still names them.
            for path in paths:
                delete_speech_profile_blob(path)
            for path in invalidate_person_speech_profile(uid, person['id'], conversation_id, segment_ids):
                if path not in paths:
                    delete_speech_profile_blob(path)
