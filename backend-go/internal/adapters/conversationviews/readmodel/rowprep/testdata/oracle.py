"""Record rowprep's oracle: Python's prepare_conversation_for_read on synthetic rows (SCA-9191).

Every case is synthetic. The script runs the real function, with only its owner reads, the
transcript-pointer decode and the sidecar clock replaced by the case's values, and writes each
case's input and Python's answer in the Firestore REST Value encoding the parity taps use.

Run from backend/ in a worktree with its .venv (the secret is the backend test suite's own):
  ENCRYPTION_SECRET=omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv \
    .venv/bin/python ../backend-go/internal/adapters/conversationviews/readmodel/rowprep/testdata/oracle.py \
    > ../backend-go/internal/adapters/conversationviews/readmodel/rowprep/testdata/cases.json
"""

import base64
import json
import math
import sys
import zlib
from datetime import datetime, timezone
from enum import Enum
from types import SimpleNamespace

sys.path.insert(0, '.')

import database.conversations as conversations  # noqa: E402
import database.notifications as notifications  # noqa: E402
import database.recurring_voices as recurring_voices  # noqa: E402
import database.review_store as review_store  # noqa: E402
import utils.agent_capabilities.transcripts as transcripts  # noqa: E402
import utils.conversations.speaker_grouping_storage as grouping  # noqa: E402
from database import transcript_pointer  # noqa: E402
from utils import encryption  # noqa: E402
from utils.other.list_budget import ListReadBudgetExhausted  # noqa: E402

OWNER = 'owner-synthetic-1'
NOW = datetime(2026, 12, 15, 6, 0, 0, tzinfo=timezone.utc)
T0 = datetime(2026, 12, 14, 15, 14, 5, 123456, tzinfo=timezone.utc)
BUDGET = 'budget'  # an owner read that ran out of the request's read budget
FAIL = 'fail'  # any other owner read failure
CASES = []


# ---- value encoding (Firestore REST Value) -------------------------------------------------


def encode(value):
    if value is None:
        return {'nullValue': None}
    if isinstance(value, Enum):
        return encode(value.value)
    if isinstance(value, bool):
        return {'booleanValue': value}
    if isinstance(value, int):
        return {'integerValue': str(value)}
    if isinstance(value, float):
        if math.isnan(value):
            return {'doubleValue': 'NaN'}
        if math.isinf(value):
            return {'doubleValue': 'Infinity' if value > 0 else '-Infinity'}
        return {'doubleValue': value}
    if isinstance(value, datetime):
        if value.tzinfo is None:
            raise TypeError('naive datetime in a row')
        value = value.astimezone(timezone.utc)
        nanos = getattr(value, '_nanosecond', 0) or value.microsecond * 1000  # as timestamp_pb() writes it
        return {'timestampValue': value.strftime('%Y-%m-%dT%H:%M:%S.') + f'{nanos:09d}' + 'Z'}
    if isinstance(value, str):
        return {'stringValue': value}
    if isinstance(value, (bytes, bytearray)):
        return {'bytesValue': base64.b64encode(bytes(value)).decode()}
    if isinstance(value, (list, tuple)):
        return {'arrayValue': {'values': [encode(item) for item in value]}}
    if isinstance(value, dict):
        if any(not isinstance(key, str) for key in value):
            raise TypeError('non-string map key')
        return {'mapValue': {'fields': {key: encode(item) for key, item in value.items()}}}
    raise TypeError(f'unencodable {type(value).__name__}')


def fact(value):
    if value in (BUDGET, FAIL):
        return {'error': value}
    return {'value': encode(value)}


# ---- stored forms ---------------------------------------------------------------------------


def sealed_json(value, compressed=True):
    payload = json.dumps(value)
    if compressed:
        payload = zlib.compress(payload.encode()).hex()
    return encryption.encrypt(payload, OWNER)


def zipped_json(value):
    return zlib.compress(json.dumps(value).encode())


def sidecar(record):
    return encryption.encrypt(json.dumps(record), OWNER)


def segment(index, text, **extra):
    row = {'id': f'seg-{index}', 'text': text, 'speaker': f'SPEAKER_0{index % 3}', 'speaker_id': index % 3}
    row.update({'is_user': False, 'person_id': None, 'start': float(index * 5), 'end': float(index * 5 + 4)})
    row.update(extra)
    return row


def base_row(row_id='conv-1', **extra):
    row = {
        'id': row_id,
        'created_at': T0,
        'status': 'completed',
        'discarded': False,
        'deleted': False,
        'source': 'omi',
        'structured': {'title': 'Planning the garden', 'overview': 'Notes.', 'category': 'other'},
    }
    row.update(extra)
    return row


def case(name, doc, *, transcript=None, time_zone=None, suggestable=(), overlay=(), now=NOW):
    """transcript: (form, outcome, segments) as storedcodec reports it; derived for inline or absent."""
    if transcript is None:
        stored = doc.get('transcript_segments')
        if 'transcript_segments' not in doc:
            transcript = ('absent', 'ok', None)
        elif isinstance(stored, list):
            transcript = ('inline', 'ok', stored)
        else:
            raise ValueError(f'{name}: give the transcript outcome for a {type(stored).__name__} form')
    CASES.append(
        dict(
            name=name,
            doc=doc,
            transcript=transcript,
            time_zone=time_zone,
            suggestable=suggestable if suggestable in (BUDGET, FAIL) else list(suggestable),
            overlay=overlay if overlay in (BUDGET, FAIL) else list(overlay),
            now=now,
        )
    )


# ---- run ------------------------------------------------------------------------------------


class _Pointer(Exception):
    pass


def _decode_pointer(uid, raw, *args, **kwargs):
    marker = raw.get('marker')
    if marker == 'absent':
        raise transcript_pointer.TranscriptBlobAbsent()
    if marker == 'corrupt':
        raise conversations.TranscriptSegmentsDecodeError('corrupt')
    if marker == 'parts':
        return grouping.MultipartSegments(raw['parts'])
    raise _Pointer('lake pointer unreadable')


def run(spec):
    calls = {'time_zone': 0, 'suggestable': 0, 'overlay': 0}

    def answer(kind, value):
        calls[kind] += 1
        if value == BUDGET:
            raise ListReadBudgetExhausted('documents')
        if value == FAIL:
            raise RuntimeError('owner read failed')
        return value

    notifications.get_cached_user_time_zone = lambda uid, **kw: answer('time_zone', spec['time_zone'])
    recurring_voices.suggestable_ids = lambda uid, **kw: set(answer('suggestable', spec['suggestable']))
    transcripts.load_entries = lambda uid, key, **kw: answer('overlay', spec['overlay'])
    review_store.require_doc = lambda uid, doc: {'source': answer('overlay', spec['overlay'])}
    conversations.decode_transcript_segments_blob = _decode_pointer
    grouping.time = SimpleNamespace(time=lambda: spec['now'].timestamp())
    want = {}
    try:
        row = conversations.prepare_conversation_for_read(spec['doc'], OWNER)
        want['row'] = None if row is None else encode(row)
    except ListReadBudgetExhausted:
        want['error'] = 'budget'
    except Exception as error:  # noqa: BLE001 - the oracle records what Python raised
        want['error'] = type(error).__name__
    form, outcome, segments = spec['transcript'][:3]
    part_ends = list(spec['transcript'][3]) if len(spec['transcript']) > 3 else None
    return {
        'case': spec['name'],
        'owner': OWNER,
        'fields': encode(spec['doc']),
        'transcript': {
            'form': form,
            'outcome': outcome,
            'segments': None if segments is None else encode(segments),
            'part_ends': part_ends,
        },
        'time_zone': fact(spec['time_zone']),
        'suggestable': fact(spec['suggestable']),
        'overlay': fact(spec['overlay']),
        'now': encode(spec['now'])['timestampValue'],
        'want': want,
        'calls': calls,
    }


# ---- cases: field pops, transcript outcomes, corrections, rule discard, user title ------------

case('rowprep-empty-document', {})
case(
    'rowprep-display-fields-popped',
    base_row(
        transcription_admission={'state': 'processing'},
        home_display='sealed-card',
        home_display_version=3,
        home_sort_at=T0,
        home_started_at=T0,
        home_projection_schema=2,
        home_has_tasks=True,
        home_list_transcript='sealed-preview',
        home_list_transcript_source_version='v1',
        live_transcript_replay_receipt={'commits': [['a']]},
        home_list_transcript_evidence={'kept': True},
    ),
)
case('rowprep-standard-inline', base_row(transcript_segments=[segment(0, 'Hello there.'), segment(1, 'Hi.')]))
case(
    'rowprep-standard-compressed',
    base_row(transcript_segments=zipped_json([segment(0, 'Compressed hello.')]), transcript_segments_compressed=True),
    transcript=('compressed', 'ok', [segment(0, 'Compressed hello.')]),
)
case(
    'rowprep-standard-compressed-corrupt',
    base_row(transcript_segments=b'not zlib', transcript_segments_compressed=True),
    transcript=('compressed', 'dropped', None),
)
case(
    'rowprep-enhanced-encrypted',
    base_row(
        data_protection_level='enhanced',
        transcript_segments=sealed_json([segment(0, 'Sealed hello.')]),
        transcript_segments_compressed=True,
    ),
    transcript=('encrypted', 'ok', [segment(0, 'Sealed hello.')]),
)
case(
    'rowprep-enhanced-malformed',
    base_row(data_protection_level='enhanced', transcript_segments='not-a-cipher', transcript_segments_compressed=True),
    transcript=('encrypted', 'empty', None),
)
case(
    'rowprep-multipart-ok',
    base_row(transcript_segments={'marker': 'parts', 'parts': [[segment(0, 'Part one.')], [segment(1, 'Part two.')]]}),
    transcript=('multipart', 'ok', [segment(0, 'Part one.'), segment(1, 'Part two.')], (1, 2)),
)
case(
    'rowprep-multipart-blob-absent',
    base_row(transcript_segments={'marker': 'absent'}),
    transcript=('multipart', 'row_absent', None),
)
case(
    'rowprep-multipart-corrupt',
    base_row(transcript_segments={'marker': 'corrupt'}),
    transcript=('multipart', 'empty', None),
)
case(
    'rowprep-lake-unavailable', base_row(transcript_segments={'marker': 'lake'}), transcript=('lake', 'unavailable', None)
)
case(
    'rowprep-user-corrections-compressed',
    base_row(user_corrections=zipped_json([{'term': 'Omi'}]), user_corrections_compressed=True),
)
case(
    'rowprep-user-corrections-encrypted',
    base_row(user_corrections=sealed_json([{'term': 'Omi'}]), user_corrections_compressed=True),
)
case(
    'rowprep-user-corrections-inline',
    base_row(user_corrections=[{'term': 'Omi'}], user_corrections_compressed=False),
)
case('rowprep-user-corrections-corrupt', base_row(user_corrections=b'not zlib', user_corrections_compressed=True))
case('rowprep-user-corrections-missing', base_row(user_corrections_compressed=True))
RULE = {'verdict': 'discard', 'decided_by': 'rule', 'reason': 'filler_only'}
case('rowprep-rule-discard', base_row(relevance_decision=RULE))
case('rowprep-rule-discard-curated', base_row(relevance_decision=RULE, starred=True))
case('rowprep-rule-discard-in-progress', base_row(relevance_decision=RULE, status='in_progress'))
case('rowprep-model-discard-kept', base_row(relevance_decision={**RULE, 'decided_by': 'model'}))
case('rowprep-user-title', base_row(user_title='My own title'))
case('rowprep-user-title-blank', base_row(user_title='   '))
case('rowprep-user-title-no-structured', base_row(user_title='Mine', structured='not a map'))

# ---- cases: speaker-grouping sidecars --------------------------------------------------------

LIVE = NOW.timestamp() + 3600
SHADOW = {'cluster': 'c-1'}


def grouped(index, values, record_id=None, **extra):
    record = {'id': f'seg-{index}' if record_id is None else record_id, 'values': values}
    return segment(index, f'Grouped {index}.', speaker_grouping_internal=sidecar(record), **extra)


def timing(scope, members, store='batch'):
    return {'scope': scope, 'timing_store': store, 'segments': members}


case(
    'rowprep-sidecar-revealed',
    base_row(
        transcript_segments=[
            grouped(
                0,
                {
                    'provider_speaker': {'id': 1, 'scope': 'live:abc'},
                    'speaker_grouping_shadow': SHADOW,
                    'speaker_grouping_shadow_expires_at': LIVE,
                },
            ),
            segment(1, 'Plain extras.', provider_speaker={'id': 9}, speaker_grouping_shadow=SHADOW),
        ]
    ),
)
case(
    'rowprep-sidecar-shadow-expired',
    base_row(
        transcript_segments=[
            grouped(0, {'provider_speaker': {'id': 1}, 'speaker_grouping_shadow': SHADOW,
                        'speaker_grouping_shadow_expires_at': NOW.timestamp() - 1}),
            grouped(1, {'speaker_grouping_shadow': SHADOW, 'speaker_grouping_shadow_expires_at': True}),
            grouped(2, {'speaker_grouping_shadow': SHADOW, 'speaker_grouping_shadow_expires_at': LIVE + 31 * 86400}),
        ]
    ),
)
case(
    'rowprep-sidecar-rejected',
    base_row(
        transcript_segments=[
            grouped(0, {'provider_speaker': {'id': 1}}, record_id='seg-9'),
            segment(1, 'Corrupt.', speaker_grouping_internal='not-a-sealed-record'),
            segment(2, 'Wrong type.', speaker_grouping_internal=5),
            segment(3, 'Null.', speaker_grouping_internal=None, provider_speaker={'id': 2}),
            segment(4, 'Values not a map.', speaker_grouping_internal=sidecar({'id': 'seg-4', 'values': [1]})),
            'a bare string segment',
        ]
    ),
)
case(
    'rowprep-sidecar-timing-unit',
    base_row(
        transcript_segments=[
            segment(
                0,
                'Unit head.',
                speaker_grouping_internal=sidecar(
                    {
                        'id': 'seg-0',
                        'timing_unit': timing(
                            'final:batch:unit-1',
                            {'seg-0': {'id': 3, 'provider': 'deepgram'}, 'seg-1': {'id': 4, 'provider': None}},
                        ),
                    }
                ),
            ),
            segment(1, 'Unit member.'),
            segment(
                2,
                'Duplicate scope.',
                speaker_grouping_internal=sidecar(
                    {'id': 'seg-2', 'timing_unit': timing('final:batch:unit-1', {'seg-2': {'id': 5, 'provider': 'x'}})}
                ),
            ),
            segment(
                3,
                'Conversation scope refused.',
                speaker_grouping_internal=sidecar(
                    {
                        'id': 'seg-3',
                        'timing_unit': timing('final:batch:conversation:c', {'seg-3': {'id': 6, 'provider': 'x'}}),
                    }
                ),
            ),
            segment(
                4,
                'Bool id refused.',
                speaker_grouping_internal=sidecar(
                    {'id': 'seg-4', 'timing_unit': timing('final:batch:unit-4', {'seg-4': {'id': True, 'provider': 'x'}})}
                ),
            ),
            segment(
                5,
                'Second unit, sync store.',
                speaker_grouping_internal=sidecar(
                    {
                        'id': 'seg-5',
                        'timing_unit': timing('final:batch:unit-5', {'seg-5': {'id': 7, 'provider': 'é'}}, 'sync'),
                    }
                ),
            ),
        ]
    ),
)
case(
    'rowprep-sidecar-segment-cap',
    base_row(
        transcript_segments=[{'id': f'seg-{i}', 'text': '.'} for i in range(256)]
        + [grouped(256, {'provider_speaker': {'id': 1}}), grouped(257, {'provider_speaker': {'id': 2}})]
    ),
)
SEALED_GROUPED = [grouped(0, {'provider_speaker': {'id': 8}})]
case(
    'rowprep-sidecar-enhanced',
    base_row(
        data_protection_level='enhanced',
        transcript_segments=sealed_json(SEALED_GROUPED),
        transcript_segments_compressed=True,
    ),
    transcript=('encrypted', 'ok', SEALED_GROUPED),
)

# ---- cases: recurring-voice privacy filter --------------------------------------------------

VOICED = [
    segment(0, 'Allowed voice.', recurring_voice_id='rv-allowed'),
    segment(1, 'Revoked voice.', recurring_voice_id='rv-revoked'),
    segment(2, 'Empty id.', recurring_voice_id=''),
    segment(3, 'Null id.', recurring_voice_id=None),
    segment(4, 'Numeric id.', recurring_voice_id=7),
    segment(5, 'No id.'),
]
case('rowprep-recurring-voice-allowed-and-denied', base_row(transcript_segments=VOICED), suggestable=['rv-allowed'])
case('rowprep-recurring-voice-read-failed', base_row(transcript_segments=VOICED), suggestable=FAIL)
case('rowprep-recurring-voice-budget', base_row(transcript_segments=VOICED), suggestable=BUDGET)
case(
    'rowprep-recurring-voice-none-linked',
    base_row(transcript_segments=[segment(0, 'Empty id.', recurring_voice_id=''), segment(1, 'Plain.')]),
    suggestable=FAIL,
)
case(
    'rowprep-recurring-voice-unhashable',
    base_row(transcript_segments=[segment(0, 'Listed.', recurring_voice_id=['rv-allowed'])]),
    suggestable=['rv-allowed'],
)
SEALED_VOICED = [segment(0, 'Sealed allowed.', recurring_voice_id='rv-allowed'), segment(1, 'Sealed revoked.', recurring_voice_id='rv-x')]
case(
    'rowprep-recurring-voice-enhanced',
    base_row(
        data_protection_level='enhanced',
        transcript_segments=sealed_json(SEALED_VOICED),
        transcript_segments_compressed=True,
    ),
    transcript=('encrypted', 'ok', SEALED_VOICED),
    suggestable=['rv-allowed'],
)

# ---- cases: manual speaker assignments ------------------------------------------------------

LABELLED = [
    segment(0, 'Speaker one says.', speaker_id=1, speaker='SPEAKER_01', speaker_id_scope='scope-a'),
    segment(1, 'Speaker two says.', speaker_id=2, speaker='SPEAKER_02', speaker_id_scope='scope-a'),
    segment(2, 'Speaker zero says.', speaker_id=0, speaker='SPEAKER_00', speaker_id_scope='scope-a',
            person_id='p-kept', speaker_match_source='voice'),
    segment(3, 'Already labelled.', speaker_id=3, speaker='SPEAKER_03', speaker_id_scope='scope-a',
            person_id='p-3', speaker_identity_status='not_user', speaker_label_source='manual'),
]
RECEIPT = {
    'speakers': {
        '1': {'person_id': 'p-1', 'is_user': False, 'generation': 2},
        '2': {'rejection': {'kind': 'not_a_person'}, 'generation': 3},
        ' 3 ': {'person_id': 'p-3', 'generation': 1},
    },
    'segments': {'seg-0': {'is_user': True, 'generation': 5}},
    'voices': {'["scope-a","SPEAKER_0"]': {'person_id': 'p-voice', 'generation': 4, 'source': 'carried'}},
}
case('rowprep-manual-speakers-inline', base_row(transcript_segments=LABELLED, manual_speaker_assignments=RECEIPT))
case(
    'rowprep-manual-speakers-compressed',
    base_row(
        transcript_segments=LABELLED,
        manual_speaker_assignments=zipped_json(RECEIPT),
        manual_speaker_assignments_compressed=True,
    ),
)
case(
    'rowprep-manual-speakers-encrypted',
    base_row(
        transcript_segments=LABELLED,
        manual_speaker_assignments=sealed_json(RECEIPT),
        manual_speaker_assignments_compressed=True,
    ),
)
case(
    'rowprep-manual-speakers-corrupt',
    base_row(
        transcript_segments=LABELLED,
        manual_speaker_assignments=b'not zlib',
        manual_speaker_assignments_compressed=True,
    ),
)
case('rowprep-manual-speakers-not-a-map', base_row(transcript_segments=LABELLED, manual_speaker_assignments=[1, 2]))
case('rowprep-manual-speakers-null', base_row(transcript_segments=LABELLED, manual_speaker_assignments=None))
case('rowprep-manual-speakers-no-transcript', base_row(manual_speaker_assignments=RECEIPT))
case(
    'rowprep-manual-speakers-rejection-overridden',
    base_row(
        transcript_segments=LABELLED,
        manual_speaker_assignments={
            'speakers': {'2': {'rejection': {'kind': 'not_me'}, 'generation': 3}},
            'segments': {'seg-x': {'speaker_id': 2, 'person_id': 'p-later', 'generation': 6}},
        },
    ),
)
case(
    'rowprep-manual-speakers-scoped',
    base_row(
        transcript_segments=LABELLED,
        manual_speaker_assignments={
            'speakers': {
                '1': {'person_id': 'p-carried', 'source': 'carried', 'speaker_id_scope': 'scope-b', 'generation': 1},
                '2': {'person_id': 'p-legacy', 'source': 'recording_legacy', 'generation': 1},
                '0': {'rejection': {'kind': 'not_me'}, 'speaker_id_scope': 'scope-b', 'generation': 1},
            },
            'segments': {
                'seg-3': {'segment_only': True, 'rejection': {'kind': 'not_me'}, 'generation': 9},
            },
        },
    ),
)
case(
    'rowprep-manual-speakers-generation-type-clash',
    base_row(
        transcript_segments=LABELLED,
        manual_speaker_assignments={
            'speakers': {'1': {'person_id': 'p-1', 'generation': 'two'}},
            'segments': {'seg-0': {'is_user': True, 'generation': 1}},
        },
    ),
)
SEALED_LABELLED = [segment(0, 'Sealed speaker one.', speaker_id=1)]
case(
    'rowprep-manual-speakers-enhanced',
    base_row(
        data_protection_level='enhanced',
        transcript_segments=sealed_json(SEALED_LABELLED),
        transcript_segments_compressed=True,
        manual_speaker_assignments=sealed_json({'speakers': {'1': {'person_id': 'p-1', 'generation': 1}}}),
        manual_speaker_assignments_compressed=True,
    ),
    transcript=('encrypted', 'ok', SEALED_LABELLED),
)

# ---- cases: speaker match scores ------------------------------------------------------------


def score(stage, speaker_id, scope=None, **extra):
    row = {'stage': stage, 'speaker_id': speaker_id, 'owner_distance': 0.31, 'status': 'no_match', 'version': 1}
    if scope is not None:
        row['speaker_id_scope'] = scope
    row.update(extra)
    return row


SCORES = [
    score('resolution', 1, 'scope-r'),
    score('capture', 1, 'scope-a'),
    score('sync', 2),
    score('capture', 1, 'scope-a', status='user'),
    score('capture', 3, 'x' * 200),
] + [score('capture', 10 + i, 'many') for i in range(17)]
case('rowprep-match-scores-inline', base_row(speaker_match_scores=SCORES))
case('rowprep-match-scores-compressed', base_row(speaker_match_scores=zipped_json(SCORES)))
case('rowprep-match-scores-encrypted', base_row(speaker_match_scores=sealed_json(SCORES)))
case('rowprep-match-scores-not-a-list', base_row(speaker_match_scores={'stage': 'capture'}))
case('rowprep-match-scores-bad-stage', base_row(speaker_match_scores=[score('later', 1)]))
case('rowprep-match-scores-bool-speaker', base_row(speaker_match_scores=[score('capture', True)]))
case('rowprep-match-scores-float-speaker', base_row(speaker_match_scores=[score('capture', 1.0)]))
case('rowprep-match-scores-scope-not-text', base_row(speaker_match_scores=[score('capture', 1, 5)]))
case('rowprep-match-scores-null', base_row(speaker_match_scores=None))
case('rowprep-match-scores-corrupt', base_row(speaker_match_scores=b'not zlib'))
case('rowprep-match-scores-empty', base_row(speaker_match_scores=[]))
case(
    'rowprep-match-scores-enhanced',
    base_row(data_protection_level='enhanced', speaker_match_scores=sealed_json(SCORES[:3])),
)

# ---- cases: recorded time -------------------------------------------------------------------

from datetime import timedelta  # noqa: E402

from google.api_core.datetime_helpers import DatetimeWithNanoseconds  # noqa: E402

START = datetime(2026, 12, 14, 15, 0, 0, tzinfo=timezone.utc)
PLACED = [segment(0, 'One.', start=1.2345675, end=4.5), segment(1, 'Two.', start=6.0, end=9.0000005)]
case('rowprep-recorded-placed', base_row(started_at=START, transcript_segments=PLACED))
case(
    'rowprep-recorded-finished-no-segments',
    base_row(started_at=START, finished_at=START + timedelta(minutes=3), arrival_at=START + timedelta(minutes=4)),
)
case(
    'rowprep-recorded-live-stub',
    base_row(started_at=START, finished_at=START + timedelta(minutes=3), status='in_progress',
             processing_admitted_at=START + timedelta(seconds=5)),
)
case(
    'rowprep-recorded-typed-span',
    base_row(recorded_start=START, recorded_end=START + timedelta(seconds=30), clock='device'),
)
case('rowprep-recorded-typed-span-bad-clock', base_row(recorded_start=START, recorded_end=START, clock='sundial'))
case('rowprep-recorded-half-span', base_row(recorded_start=START, recorded_end=None, started_at=START))
case(
    'rowprep-recorded-reversed-span',
    base_row(recorded_start=START, recorded_end=START - timedelta(seconds=1), started_at=START),
)
case(
    'rowprep-recorded-sync-receipt',
    base_row(
        started_at=START,
        transcript_segments=PLACED,
        sync_recorded_end_at=START + timedelta(seconds=40),
        last_speech_at=START + timedelta(seconds=20),
    ),
)
case(
    'rowprep-recorded-sync-revision',
    base_row(started_at=START, sync_content_revision=2, finished_at=START + timedelta(seconds=50)),
)
case(
    'rowprep-recorded-unplaced',
    base_row(
        started_at=START,
        transcript_segments=[
            segment(0, 'Unplaced.', audio_alignment='unplaced', start=1.0, end=2.0),
            segment(1, 'Bool start.', start=True, end=3.0),
            segment(2, 'Infinite.', start=0.0, end=float('inf')),
            segment(3, 'Empty interval.', start=5.0, end=5.0),
            'bare',
        ],
        finished_at=START + timedelta(seconds=70),
    ),
)
case(
    'rowprep-recorded-evidence-not-a-map',
    base_row(started_at=START, capture_evidence='live'),
)
case('rowprep-recorded-live-evidence', base_row(started_at=START, capture_evidence={'origin': 'live'},
                                                finished_at=START + timedelta(seconds=9)))
case('rowprep-recorded-epoch-start', base_row(started_at=START.timestamp() + 0.0000015, transcript_segments=PLACED))
case('rowprep-recorded-iso-start', base_row(started_at='2026-12-14T15:00:00.5Z', transcript_segments=PLACED))
case(
    'rowprep-recorded-nanoseconds',
    base_row(
        started_at=DatetimeWithNanoseconds(2026, 12, 14, 15, 0, 0, nanosecond=123456789, tzinfo=timezone.utc),
        created_at=DatetimeWithNanoseconds(2026, 12, 14, 15, 0, 1, nanosecond=987654321, tzinfo=timezone.utc),
    ),
)
case(
    'rowprep-recorded-nanoseconds-placed',
    base_row(
        started_at=DatetimeWithNanoseconds(2026, 12, 14, 15, 0, 0, nanosecond=123456789, tzinfo=timezone.utc),
        transcript_segments=PLACED,
    ),
)

# ---- cases: neutral minimum titles ----------------------------------------------------------

ECHO = [segment(0, 'Okay so this is   the start of it. And then more.'), segment(1, 'Second line here.')]
ECHO_TITLE = 'Okay so this is the start of it.'
SHORT = dict(started_at=START, finished_at=START + timedelta(seconds=30), transcript_segments=ECHO)
case(
    'rowprep-minimum-title-short-zoned',
    base_row(structured={'title': ECHO_TITLE, 'overview': ''}, **SHORT),
    time_zone='America/New_York',
)
case('rowprep-minimum-title-short-utc', base_row(structured={'title': ECHO_TITLE}, **SHORT), time_zone=None)
case(
    'rowprep-minimum-title-floor',
    base_row(
        structured={'title': 'Whatever', 'title_provenance': 'server_minimum'},
        summary_blocked_reason='content_below_floor',
        started_at=START,
    ),
    time_zone='Asia/Kolkata',
)
case(
    'rowprep-minimum-title-floor-decision',
    base_row(
        structured={'title': 'Whatever', 'title_provenance': 'historical_minimum'},
        relevance_decision={'verdict': 'keep', 'reason': 'content_below_floor'},
        started_at=None,
    ),
)
case(
    'rowprep-minimum-title-owed',
    base_row(
        structured={'title': 'Stand in', 'title_provenance': 'historical_minimum'},
        summary_due_at=START,
        started_at=datetime(2026, 12, 14, 0, 5, tzinfo=timezone.utc),
    ),
    time_zone='Europe/Berlin',
)
case(
    'rowprep-minimum-title-real-title-kept',
    base_row(structured={'title': 'A real generated title'}, **SHORT),
    time_zone='America/New_York',
)
case('rowprep-minimum-title-user-title', base_row(user_title='Mine', structured={'title': ECHO_TITLE}, **SHORT))
case(
    'rowprep-minimum-title-dead-letter',
    base_row(finalization_status='dead_letter', structured={'title': ECHO_TITLE}, **SHORT),
)
case(
    'rowprep-minimum-title-own-key-refused',
    base_row(own_key_refusal='byok_quota', structured={'title': ECHO_TITLE}, **SHORT),
)
LAZY = [segment(0, 'one two three four five six seven eight nine ten'), segment(1, 'More.')]
case(
    'rowprep-minimum-title-lazy-preview',
    base_row(structured={'title': 'one two three four five six seven eight'}, transcript_segments=LAZY,
             started_at=START),
    time_zone='America/Los_Angeles',
)
case(
    'rowprep-minimum-title-zone-failed',
    base_row(structured={'title': ECHO_TITLE}, **SHORT),
    time_zone=FAIL,
)
case('rowprep-minimum-title-zone-budget', base_row(structured={'title': ECHO_TITLE}, **SHORT), time_zone=BUDGET)
case('rowprep-minimum-title-zone-unknown', base_row(structured={'title': ECHO_TITLE}, **SHORT), time_zone='Mars/Base')
case(
    'rowprep-minimum-title-long-echo',
    base_row(
        structured={'title': 'This sentence keeps going well past the sixty character'},
        transcript_segments=[segment(0, 'This sentence keeps going well past the sixty character budget so it is cut')],
        started_at=START,
        finished_at=START + timedelta(seconds=10),
    ),
)
UNICODE_ECHO = 'Ça a été une très très longue journée à Zürich\u3000avec énormément de réunions ici'
case(
    'rowprep-minimum-title-unicode-echo',
    base_row(
        structured={'title': 'Ça a été une très très longue journée à Zürich avec'},
        transcript_segments=[segment(0, UNICODE_ECHO)],
        started_at=START,
        finished_at=START + timedelta(seconds=60),
    ),
)
case('rowprep-minimum-title-structured-not-a-map', base_row(structured='text title', **SHORT))
case(
    'rowprep-minimum-title-decision-not-a-map',
    base_row(structured={'title': 'x'}, relevance_decision='discard', started_at=START),
)

# ---- cases: transcript corrections and translations -----------------------------------------

import hashlib  # noqa: E402

from models.transcript_segment import legacy_conversation_segment_id  # noqa: E402


def fix(index, before, after, *, kind='term', segment_id=None, start=None, **extra):
    row = {
        'undone': False,
        'segment_index': index,
        'segment_id': f'seg-{index}' if segment_id is None else segment_id,
        'start': float(index * 5) if start is None else start,
        'before': before,
        'after': after,
        'kind': kind,
        'source': 'user',
        'change_id': 'chg-1',
        'created_at': START,
    }
    row.update(extra)
    return row


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


# project_home tests the decoded speech before applying any transcript correction.
END_RECORD = dict(v3_end_record=True, summary_output_present=True, summary_covers_through=3, v3_notes_written=True)
case('rowprep-end-empty', base_row(**END_RECORD, transcript_segments=[]))
case(
    'rowprep-end-blank-corrected',
    base_row(**END_RECORD, transcript_segments=[segment(0, '  ')], user_title='Mine', has_transcript_corrections=True),
    overlay=[fix(0, '  ', 'Edited text', kind='transcript')],
)
case(
    'rowprep-end-speech-corrected',
    base_row(**END_RECORD, transcript_segments=[segment(0, 'Speech')], has_transcript_corrections=True),
    overlay=[fix(0, 'Speech', '', kind='transcript')],
)


SPOKEN = [
    segment(0, 'Omis Omi_ Omi. éOmi Omi'),
    segment(1, 'Talk to omi later.'),
    segment(2, 'Leave this alone.'),
]
CORRECTED = dict(has_transcript_corrections=True, transcript_segments=SPOKEN)
case(
    'rowprep-corrections-inline-overlay',
    base_row(transcript_correction_overlay={'sealed': 'doc'}, **CORRECTED),
    overlay=[fix(0, 'Omi', 'OMI'), fix(1, 'Talk to omi later.', 'Talk to Omi later.', kind='transcript')],
)
case(
    'rowprep-corrections-stored-overlay',
    base_row(**CORRECTED),
    overlay=[fix(0, 'Omi', 'OMI'), fix(2, 'alone', 'be', undone=True), fix(-1, 'this', 'that', start=10.0,
                                                                           segment_id='seg-2')],
)
NAMELESS = [{key: value for key, value in line.items() if key != 'id'} for line in SPOKEN]
case(
    'rowprep-corrections-negative-place-without-an-id',
    base_row(has_transcript_corrections=True, transcript_segments=NAMELESS),
    overlay=[fix(-1, 'this', 'that', start=10.0, segment_id='')],
)
case(
    'rowprep-corrections-line-named-by-segment-id',
    base_row(has_transcript_corrections=True, transcript_segments=[
        segment(9, 'Said before.', id=None), *(dict(line, segment_id=f'old-{i}') for i, line in enumerate(NAMELESS))
    ]),
    overlay=[fix(2, 'this', 'that', segment_id='old-2')],
)
case(
    'rowprep-corrections-found-by-id-without-a-start',
    base_row(**CORRECTED),
    overlay=[{key: value for key, value in fix(0, 'Omi', 'OMI').items() if key != 'start'}],
)
case('rowprep-corrections-anchor-changed', base_row(**CORRECTED), overlay=[fix(0, 'Omi', 'OMI', segment_id='seg-9')])
case('rowprep-corrections-start-changed', base_row(**CORRECTED), overlay=[fix(0, 'Omi', 'OMI', start=99.0)])
MOVED = [segment(9, 'Said before.')] + [dict(line, start=line['start'] + 7.0, end=line['end'] + 7.0) for line in SPOKEN]
case(
    'rowprep-corrections-line-moved',
    base_row(has_transcript_corrections=True, transcript_segments=MOVED),
    overlay=[fix(0, 'Omi', 'OMI'), fix(1, 'Talk to omi later.', 'Talk to Omi later.', kind='transcript')],
)
TWINS = [segment(0, 'Omi one.'), segment(1, 'Omi two.', id='seg-0')]
case(
    'rowprep-corrections-two-lines-one-id',
    base_row(has_transcript_corrections=True, transcript_segments=TWINS),
    overlay=[fix(1, 'Omi', 'OMI', segment_id='seg-0')],
)
case(
    'rowprep-corrections-two-lines-one-id-start-changed',
    base_row(has_transcript_corrections=True, transcript_segments=TWINS),
    overlay=[fix(1, 'Omi', 'OMI', segment_id='seg-0', start=99.0)],
)
case('rowprep-corrections-index-beyond', base_row(**CORRECTED), overlay=[fix(7, 'Omi', 'OMI')])
case(
    'rowprep-corrections-input-changed',
    base_row(**CORRECTED),
    overlay=[fix(1, 'Something else.', 'x', kind='transcript')],
)
case('rowprep-corrections-not-a-map', base_row(**CORRECTED), overlay=['not a correction'])
case('rowprep-corrections-overlay-failed', base_row(**CORRECTED), overlay=FAIL)
case('rowprep-corrections-overlay-budget', base_row(**CORRECTED), overlay=BUDGET)
case(
    'rowprep-corrections-stored-original-restored',
    base_row(has_transcript_corrections=True,
             transcript_segments=[segment(0, 'Projected text.', original_text='Spoken text.')]),
    overlay=FAIL,
)
case('rowprep-corrections-no-transcript', base_row(has_transcript_corrections=True), overlay=[fix(0, 'a', 'b')])
case('rowprep-corrections-flag-off', base_row(transcript_segments=SPOKEN), overlay=[fix(0, 'Omi', 'OMI')])
LEGACY = [{'text': 'Legacy omi row.', 'start': 0.0, 'end': 2.0}]
case(
    'rowprep-corrections-legacy-anchor',
    base_row(has_transcript_corrections=True, transcript_segments=LEGACY),
    overlay=[
        fix(0, 'omi', 'Omi', segment_id=legacy_conversation_segment_id('conv-1', 0), start=0.0,
            legacy_anchor=True, conversation_id='conv-1')
    ],
)
case(
    'rowprep-corrections-replacement-not-text',
    base_row(**CORRECTED),
    overlay=[fix(2, 'absent-term', 5), fix(0, 'Omi', 7)],
)
case(
    'rowprep-corrections-replacement-not-text-unmatched',
    base_row(**CORRECTED),
    overlay=[fix(2, 'absent-term', 5)],
)
TRANSLATED = [
    segment(0, 'Hello omi.', translations=[
        {'lang': 'es', 'text': 'Hola Omi.'},
        {'lang': 'fr', 'text': 'Bonjour omi.'},
        {'lang': 'de', 'text': 'Hallo omi.'},
    ]),
    segment(1, 'Plain words.', translations=[{'lang': 'de', 'text': 'Schlichte Worte.'}, {'lang': 'it', 'text': 'x'}]),
    segment(2, 'No translations.', translations=None),
    {'text': 'Legacy translated.', 'start': 15.0, 'end': 16.0, 'translations': [{'lang': 'pt', 'text': 'Legado.'}]},
]
MATERIALIZED = {
    'seg-0': {'es': {'source': sha('Hello Omi.'), 'translation': sha('Hola Omi.')},
              'fr': {'source': sha('Hello omi.'), 'translation': sha('Bonjour omi.')}},
    'seg-1': {'it': 'not a map'},
    legacy_conversation_segment_id('conv-1', 3): {'pt': {'source': sha('Legacy translated.'),
                                                         'translation': sha('Legado.')}},
}
for form, stored in (('inline', MATERIALIZED), ('compressed', zipped_json(MATERIALIZED)),
                     ('encrypted', sealed_json(MATERIALIZED)), ('corrupt', b'not zlib')):
    case(
        f'rowprep-translations-{form}',
        base_row(has_transcript_corrections=True, transcript_segments=TRANSLATED,
                 translation_materializations=stored),
        overlay=[fix(0, 'omi', 'Omi')],
    )
case(
    'rowprep-translations-segment-without-text',
    base_row(has_transcript_corrections=True,
             transcript_segments=[{'id': 'seg-0', 'start': 0.0, 'translations': [{'lang': 'es', 'text': 'x'}]}]),
    overlay=[],
)
case(
    'rowprep-corrections-enhanced',
    base_row(
        data_protection_level='enhanced',
        has_transcript_corrections=True,
        transcript_segments=sealed_json(SPOKEN),
        transcript_segments_compressed=True,
    ),
    transcript=('encrypted', 'ok', SPOKEN),
    overlay=[fix(0, 'Omi', 'OMI')],
)

# ---- cases: multipart sidecar limits apply per part -----------------------------------------

FIRST_PART = [{'id': f'seg-{i}', 'text': '.'} for i in range(200)]
SECOND_PART = [{'id': f'seg-{200 + i}', 'text': '.'} for i in range(100)] + [
    grouped(300, {'provider_speaker': {'id': 4}}),
    segment(301, 'Plain extras in a part.', provider_speaker={'id': 9}),
]
case(
    'rowprep-sidecar-multipart-per-part',
    base_row(transcript_segments={'marker': 'parts', 'parts': [FIRST_PART, SECOND_PART]}),
    transcript=('multipart', 'ok', FIRST_PART + SECOND_PART, (200, 302)),
)


if __name__ == '__main__':
    # One case per line keeps the file small and each case's diff on its own line.
    sys.stdout.write('[\n' + ',\n'.join(json.dumps(run(spec), sort_keys=True) for spec in CASES) + '\n]\n')
