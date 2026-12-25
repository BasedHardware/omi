"""What of a deleted recording's row is erased and what is kept, and who counts as its deleter."""

from datetime import datetime, timedelta, timezone

from google.cloud import firestore
import pytest

from database import conversation_tombstones as tombstones
from database import conversations_v3_text_erasure as text_erasure
from database.batch_shared_units import SharedUnits
from database.conversations_v3_source_fence import SOURCE_FENCE_FIELDS
from utils.conversations import media_disclosure
from utils.observability.recording_text_reasons import OriginalOutcome as Original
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
    """Reads by path. No artifact and no upload names the unit."""

    def __init__(self, rows, path=()):
        self.rows, self.path = rows, path

    def collection(self, name):
        return _Store(self.rows, (*self.path, name))

    document = collection

    def where(self, *_args, **_kwargs):
        return self

    limit = where

    def stream(self, **_kwargs):
        return []

    def get(self):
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
        (None, {'deleted_by_owner': True}, False),
        ({'deleted': True}, {'conversation_id': 'other'}, True),  # Not by its owner.
        ({'deleted': True, 'v3_text_erasure': 'erased'}, None, False),
        (None, None, True),  # A merge removes rows too.
        (None, {'conversation_id': 'other'}, True),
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


@pytest.mark.parametrize('at', [AT + 30 * MINUTE, None], ids=['outside', 'no time'])
def test_one_picture_outside_the_deletion_keeps_everything(at):
    span, inside = [(AT + MINUTE, AT + 2 * MINUTE)], AT + 1.5 * MINUTE
    row = {'started_at': AT, 'data_protection_level': 'standard', 'transcript_segments': []}
    assert text_erasure._reason_to_keep('u', row, span, AT + 60 * MINUTE, [inside]) is None
    reason = text_erasure._reason_to_keep('u', row, span, AT + 60 * MINUTE, [inside, at])
    assert reason is Outcome.KEPT_OTHER_PICTURES


@pytest.mark.parametrize(
    'words', [{'transcript_segments': [SAID]}, {'structured.title': SAID}, {'later_field': [SAID]}]
)
def test_an_emptied_row_takes_no_words(words):
    assert text_erasure.holds_words(words)
    assert not text_erasure.holds_words(
        {'v3_audio_purge_pending': False, 'audio_files': [], 'v3_audio_purge_attempts': 2}
    )


CAPTURED = {'conversation_id': 'captured', 'conversation_ids': ['gone']}
INTO = {'target_conversation_id': 'gone'}
LIVING, UNPROVEN = Original.KEPT_OTHER_CONVERSATION, Original.KEPT_UNPROVEN


def _both(*ids):
    return {**CAPTURED, 'conversation_ids': ['gone', *ids]}


@pytest.mark.parametrize(
    'job, result, row, record, reason',
    [
        (CAPTURED, CAPTURED, None, None, None),
        (CAPTURED, {}, None, None, None),
        # With a row or a deletion record of its own it is judged like every other id.
        (CAPTURED, CAPTURED, {'recording': True}, None, LIVING),
        (CAPTURED, CAPTURED, {'deleted': True, 'sync_merged_into': 'living'}, None, LIVING),
        (CAPTURED, CAPTURED, None, {'conversation_id': 'captured'}, UNPROVEN),
        (CAPTURED, CAPTURED, None, {'deleted_by_owner': True}, None),
        # Its speech went there once, and nothing says why the row is gone.
        (_both('captured'), CAPTURED, None, None, UNPROVEN),
        (CAPTURED, {**CAPTURED, 'projection': {'conversation_id': 'captured'}}, None, None, UNPROVEN),
        # The owner has to have deleted every place its speech went to.
        (_both('theirs'), CAPTURED, None, None, None),
        (_both('theirs', 'living'), CAPTURED, None, None, LIVING),
        (_both('theirs', 'merged'), CAPTURED, None, None, LIVING),
        (_both('theirs', 'ours'), CAPTURED, None, None, LIVING),
        (_both('theirs', 'unknown'), CAPTURED, None, None, UNPROVEN),
        # The unit does not say where its speech went.
        ({'conversation_id': 'captured'}, {'projection': {'conversation_id': 'gone'}}, None, None, UNPROVEN),
        ({**CAPTURED, 'conversation_ids': []}, {}, None, None, UNPROVEN),
        # An upload into this very recording that never got further. Only its target proves that.
        ({'conversation_id': 'gone', 'projection_binding': INTO}, {}, None, None, None),
        (
            {'conversation_id': 'gone', 'projection_binding': INTO, 'unit_kind': 'capture_span'},
            {},
            None,
            None,
            UNPROVEN,
        ),
        ({'conversation_id': 'gone'}, {}, None, None, UNPROVEN),
        ({'conversation_id': 'gone', 'projection_binding': {}}, _both('living'), None, None, LIVING),
        # The same upload, but a living recording is its target or its source.
        (
            {'conversation_id': 'gone', 'projection_binding': {'target_conversation_id': 'living'}},
            {},
            None,
            None,
            LIVING,
        ),
        ({'conversation_id': 'gone', 'capture_source_conversation_id': 'living'}, {}, None, None, LIVING),
        ({**_both('gone'), 'capture_source_conversation_id': 'living'}, {}, None, None, LIVING),
        ({'conversation_id': 'gone', 'capture_source_conversation_id': 'unknown'}, {}, None, None, UNPROVEN),
        ({**_both('gone'), 'projection_binding': {'target_conversation_id': 'unknown'}}, {}, None, None, UNPROVEN),
    ],
)
def test_the_id_of_the_capture_time_is_no_conversation_once_the_speech_has_one(job, result, row, record, reason):
    conversations, records = ('users', 'u', 'conversations'), ('users', 'u', 'deleted_conversations')
    rows = {
        (*conversations, 'gone'): {'recording': True, 'deleted': True},
        (*conversations, 'living'): {'recording': True},
        (*conversations, 'merged'): {'recording': True, 'deleted': True, 'sync_merged_into': 'living'},
        (*conversations, 'ours'): {'recording': True, 'deleted': True},
        (*records, 'ours'): {'conversation_id': 'ours'},
        (*records, 'theirs'): {'deleted_by_owner': True},
        ('prod_jobs', 'unit'): job,
        ('prod_results', 'unit'): result,
    }
    if row is not None:
        rows[(*conversations, 'captured')] = row
    if record is not None:
        rows[(*records, 'captured')] = record
    shared = SharedUnits(_Store(rows), 'u', 'prod', ['gone'])
    assert shared.reason(['gone'], job, 'unit') is reason
    # The file was registered before the speech had a conversation, so it names the first id only.
    artifact = {'segment_id': 'unit', 'conversation_ids': [job['conversation_id']]}
    assert shared.reason(['gone'], artifact, 'unit') is reason


@pytest.mark.parametrize('job, fed', [(CAPTURED, {'gone'}), ({'conversation_id': 'captured'}, {'captured'})])
def test_an_upload_fed_the_conversations_its_units_name(job, fed):
    shared = SharedUnits(_Store({('prod_jobs', 'unit'): job}), 'u', 'prod', ['gone'])
    assert shared.fed_by({'segment_ids': ['unit']}) == fed
