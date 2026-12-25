"""What of a deleted recording's row is erased and what is kept, and who counts as its deleter."""

from datetime import datetime, timedelta, timezone

from google.cloud import firestore
import pytest

from database import conversation_tombstones as tombstones
from database import conversations_v3_text_erasure as text_erasure
from database.batch_shared_units import SharedUnits
from database.conversations_v3_source_fence import SOURCE_FENCE_FIELDS
from utils.conversations import media_disclosure
from utils.observability.recording_text_reasons import RecordingTextOutcome as Outcome

AT = datetime(2026, 12, 1, tzinfo=timezone.utc)
MINUTE = timedelta(minutes=1)
SAID = 'synthetic secret'


def _after(row):
    left = {**row, **text_erasure.without_words(row)}
    return {field: value for field, value in left.items() if value is not firestore.DELETE_FIELD}


def test_every_place_that_holds_words_is_emptied():
    words = {
        'transcript_segments': b'encrypted',
        'structured': {'title': SAID, 'overview': SAID, 'action_items': [{'description': SAID}]},
        'external_data': {'text': SAID, 'recording_session_id': 's'},
        'apps_results': [{'content': SAID}],
        'plugins_results': [{'content': SAID}],
        'suggested_summarization_apps': ['app'],
        'title': SAID,
        'photos': [{'description': SAID}],
        'geolocation': {'address': SAID},
        'a.name with a dot': SAID,
        'written_by_a_later_version': [SAID],
    }
    flags = {'transcript_segments_compressed': True, 'transcript_parts_present': True, 'has_photos': True}
    left = _after({'id': 'r', 'status': 'completed', **words, **flags})
    assert left == {
        'id': 'r',
        'status': 'completed',
        'transcript_segments': [],
        'structured': {},
        'external_data': {'recording_session_id': 's'},
        'a.name with a dot': SAID,  # Its delete is addressed by the quoted path, below.
    }
    patch = text_erasure.without_words({**words, **flags})
    assert patch['`a.name with a dot`'] is firestore.DELETE_FIELD
    assert text_erasure.without_words({'transcript_segments': [], 'structured': {}, 'external_data': {}}) == {}


def test_the_fields_that_guard_neighbouring_cards_survive():
    """Readers judge a neighbour's media and a late upload by these. One lost field could show a removed part."""
    flags = {'recording', 'deleted', 'discarded', 'is_locked', 'manual_end', 'v3_derived', 'pre_pairing_quarantined'}
    flags |= {'v3_audio_erased', 'v3_audio_purge_pending'}
    fields = (*media_disclosure._SOURCE_FIELDS, *SOURCE_FENCE_FIELDS)
    row = {field: True if field in flags else 'text' for field in fields}
    row.update(claims=[], deleted_spans=[{'conversation_id': 'card', 'start': AT, 'end': AT}], sync_merged_from=['a'])
    row.update(sync_live_target={'conversation_id': 'live'}, started_at=AT, finished_at=AT)
    assert text_erasure.without_words(row) == {}


@pytest.mark.parametrize('by_owner', [True, False])
def test_only_an_owners_delete_leaves_the_mark(by_owner):
    payload = tombstones._tombstone_payload('card', {}, by_owner=by_owner)
    assert payload.get(tombstones.OWNER_DELETED_FIELD) is (True if by_owner else None)


def _reason(spans, *lines, **row):
    segments = [{'start': start, 'end': end, 'text': text} for start, end, text in lines]
    row = {'started_at': AT, 'data_protection_level': 'standard', 'transcript_segments': segments, **row}
    return text_erasure._reason_to_keep('u', row, spans, AT + 60 * MINUTE)


def test_words_decide_and_silence_does_not():
    span = [(AT + MINUTE, AT + 2 * MINUTE)]
    window = {'finished_at': AT + 30 * MINUTE}
    # Silence before and after, an empty line outside, and a second of rounding.
    assert _reason(span, (60, 100, SAID), (300, 400, ' '), (99, 120.9, SAID), **window) is None
    assert _reason(span, (60, 100, SAID), (300, 400, SAID), **window) is Outcome.KEPT_OTHER_WORDS
    assert _reason(span, **window) is None
    late = {text_erasure.SPEECH_LANDED_FIELD: AT + 61 * MINUTE}
    assert _reason(span, (60, 100, SAID), **late) is Outcome.KEPT_LANDED_AFTER_DELETE
    with pytest.raises(text_erasure.WordsUnreadable):
        _reason(span, transcript_segments={'object': 'elsewhere'})
    with pytest.raises(text_erasure.WordsUnreadable):
        _reason(span, (60, 100, SAID), started_at=None)


class _Store:
    """Reads by path only, which is all ``SharedUnits`` does."""

    def __init__(self, rows, path=()):
        self.rows, self.path = rows, path

    def collection(self, name):
        return _Store(self.rows, (*self.path, name))

    document = collection

    def get(self, _fields=None):
        self.exists, self.data = self.path in self.rows, self.rows.get(self.path)
        return self

    def to_dict(self):
        return self.data


@pytest.mark.parametrize(
    'other, tombstone, stays',
    [
        ({'recording': True}, None, True),
        ({'sync_merged_into': 'living'}, None, True),
        ({'deleted': True, 'sync_merged_into': 'gone'}, None, False),
        ({'deleted': True}, {'deleted_by_owner': True}, False),
        ({'deleted': True}, {'conversation_id': 'other'}, True),  # We deleted it, so its words may be the last.
        ({'deleted': True, 'v3_text_erasure': 'erased'}, None, False),
        (None, None, False),
    ],
)
def test_a_shared_unit_stays_while_another_recording_needs_it(other, tombstone, stays):
    user = ('users', 'u')
    rows = {
        (*user, 'conversations', 'gone'): {'recording': True, 'deleted': True},
        (*user, 'conversations', 'living'): {'recording': True},
        ('prod_jobs', 'unit'): {'conversation_id': 'gone', 'conversation_ids': ['gone', 'other']},
    }
    if other is not None:
        rows[(*user, 'conversations', 'other')] = other
    if tombstone:
        rows[(*user, 'deleted_conversations', 'other')] = tombstone
    shared = SharedUnits(_Store(rows), 'u', 'prod', ['gone'])
    assert shared.keep(['gone'], {'conversation_id': 'gone'}, 'unit') is stays
    # A conversation that is no raw recording is purged as before.
    rows[(*user, 'conversations', 'gone')] = {'v3_derived': True}
    assert SharedUnits(_Store(rows), 'u', 'prod', ['gone']).keep(['gone'], {}, 'unit') is False
