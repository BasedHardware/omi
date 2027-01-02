"""Write oracle.json: Python's own detail-read answers over synthetic rows, for detailread's test.

Run from backend/ with a synthetic secret (never a real one):

    ENCRYPTION_SECRET=omi-synthetic-test-secret-0123456789abcdef \
        PYTHONPATH=. .venv/bin/python \
        ../backend-go/internal/adapters/conversationviews/readmodel/detailread/testdata/oracle.py

Four case kinds, each named after the lane-R tap it stands in for:
- "detail": the real get_conversation_by_id over an in-memory Firestore (conversations, their
  photos, deleted_conversations). Python's paid-lock heal is replaced by the answer contract §4
  gives when Go cannot heal: eligible() raises RecoveryUnavailable for a paid owner (503) and
  returns False for an unpaid one (402). Go never writes, so nothing else is replaced.
- "finish": the router's live-summary block, then present_generated_note_sections, on a row.
- "cohort": live_recap_enabled under CONVERSATIONS_V3_LIVE_RECAP_COHORT.
- "notes": present_generated_note_sections over one section body.

Datetimes are {"$t": RFC 3339}; Python floats keep a fraction or an exponent in the JSON.
"""

import base64
import copy
import json
import os
import sys
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException

import routers.conversations as router
from config import conversations_v3 as v3_config
from database import conversations as conversations_db
from database import conversations_v3_processing as processing
from utils.conversations import historical_projection, paid_lock_recovery, home_titles
from utils.conversations.render import present_generated_note_sections, redact_legacy_live_recap_sections
from utils.conversations.v3 import policy
from utils.encryption import encrypt

UID = 'synthetic-uid-1'
OTHER = 'synthetic-uid-2'
T0 = datetime(2026, 12, 1, 10, 0, 0, 250000, tzinfo=timezone.utc)
U1 = '3f2a9c1e-8b4d-4e6f-9a1b-2c3d4e5f6a7b'
U2 = '7b6a5f4e-3d2c-4b1a-8f9e-0d1c2b3a4f5e'
U3 = 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee'
UNKNOWN = '11111111-2222-4333-8444-555555555555'


class Snap:
    def __init__(self, data):
        self._data = data
        self.exists = data is not None
        self.update_time = None

    def to_dict(self):
        return copy.deepcopy(self._data)


class Ref:
    def __init__(self, store, path):
        self.store, self.path = store, path

    def collection(self, name):
        return Ref(self.store, self.path + (name,))

    def document(self, name):
        return Ref(self.store, self.path + (name,))

    def get(self, **_):
        return Snap(self.store.get(self.path))

    def stream(self, **_):
        return [Snap(v) for k, v in sorted(self.store.items()) if k[:-1] == self.path]


class Client(Ref):
    def __init__(self, store):
        super().__init__(store, ())


def conversation(cid, **fields):
    row = {
        'id': cid,
        'created_at': T0,
        'started_at': T0,
        'finished_at': T0 + timedelta(minutes=5),
        'status': 'completed',
        'source': 'omi',
        'discarded': False,
        'structured': {'title': 'Synthetic title ' + cid, 'overview': 'Synthetic overview.', 'emoji': '🧪'},
        'transcript_segments': [],
        'has_photos': False,
    }
    row.update(fields)
    return row


def store_of(given):
    store = {}
    for row in given.get('rows', []):
        doc = row.get('$doc', row.get('id'))
        store[('users', UID, 'conversations', doc)] = {k: v for k, v in row.items() if k != '$doc'}
    for cid in given.get('tombstones', []):
        store[('users', UID, 'deleted_conversations', cid)] = {'deleted_at': T0}
    for cid, photos in given.get('photos', {}).items():
        for photo in photos:
            store[('users', UID, 'conversations', cid, 'photos', photo['id'])] = photo
    return store


def run_detail(case):
    client = Client(store_of(case['given']))
    paid = case['given'].get('subscription')

    def eligible(uid):
        if paid in ('paid', 'error'):
            raise paid_lock_recovery.RecoveryUnavailable('synthetic')
        return False

    originals = (conversations_db.db, conversations_db.get_firestore_client, paid_lock_recovery.eligible)
    conversations_db.db = client
    conversations_db.get_firestore_client = lambda: client
    paid_lock_recovery.eligible = eligible
    query = case['query']
    try:
        served = router.get_conversation_by_id(
            query['id'],
            source=query.get('source'),
            include_discarded=None,
            uid=UID,
            include_translations=False,
            translation_cursor=None,
        )
        return {'status': 200, 'id': served.get('id'), 'source': served.get('source'), 'photos': served.get('photos')}
    except HTTPException as error:
        return {'status': error.status_code, 'detail': error.detail}
    finally:
        conversations_db.db, conversations_db.get_firestore_client, paid_lock_recovery.eligible = originals


def finish(row, live_recap):
    conversation = copy.deepcopy(row)
    preview = None
    if live_recap:
        preview = processing.read_live_summary(UID, conversation)
    else:
        redact_legacy_live_recap_sections(conversation)
    conversation.pop('live_summary', None)
    conversation.pop(policy.LIVE_SUMMARY_FIELD, None)
    if preview:
        conversation['live_summary'] = preview
    return present_generated_note_sections(conversation)


def live_block(row, live_recap):
    conversation = copy.deepcopy(row)
    preview = None
    if live_recap:
        preview = processing.read_live_summary(UID, conversation)
    else:
        redact_legacy_live_recap_sections(conversation)
    conversation.pop('live_summary', None)
    conversation.pop(policy.LIVE_SUMMARY_FIELD, None)
    if preview:
        conversation['live_summary'] = preview
    return conversation


def hold(row):
    """get_conversation_by_id lines 1925-1927 with no admission: homeproject.DetailHold's oracle."""
    return historical_projection.project(home_titles.placeholder_title_wire(copy.deepcopy(row)))


def order_case(name, row, diverges):
    """The full order live block, hold, cleanup; and Finish's two old single positions."""
    held_in = live_block(row, False)
    held_out = hold(held_in)
    return {
        'name': name,
        'row': encode(row),
        'hold_in': encode(held_in),
        'hold_out': encode(held_out),
        'then': encode(present_generated_note_sections(copy.deepcopy(held_out))),
        'diverges': diverges,
        'single_before': encode(hold(present_generated_note_sections(live_block(row, False)))),
        'single_after': encode(present_generated_note_sections(live_block(hold(row), False))),
    }


def order_cases():
    fallback = conversation(
        'c-order-a',
        v3_derived=True,
        status='in_progress',
        summary_covers_through=T0,
        transcript_segments=[segment(U1, 0, 1.5, 'Live words')],
        structured={'title': 'Discussion notes', 'sections': [{'heading': 'Agenda', 'body_markdown': 'Live body'}]},
    )
    historical = conversation(
        'c-order-b',
        processing_tier='historical',
        v3_derived=True,
        v3_notes_written=True,
        transcript_segments=[segment(U1, 0, 1.5, 'Old words')],
        structured={
            'title': 'Kept title',
            'overview': '',
            'sections': [{'heading': 'Notes', 'body_markdown': f'({U1})'}],
        },
    )
    return [
        order_case('detailread-order-fallback-title-redacted', fallback, 'single_after'),
        order_case('detailread-order-historical-citation-only-notes', historical, 'single_before'),
    ]


def detail_cases():
    live = conversation('c-live')
    deleted_bridge = conversation('c-donor', deleted=True, discarded=True, sync_merged_into='c-live')
    photo_row = conversation('c-photos', has_photos=True)
    return [
        ('detailread-missing', {'rows': [live]}, {'id': 'c-absent'}),
        ('detailread-served', {'rows': [live]}, {'id': 'c-live'}),
        (
            'detailread-recording',
            {'rows': [conversation('c-rec', recording=True, status='in_progress')]},
            {'id': 'c-rec'},
        ),
        ('detailread-soft-deleted-no-bridge', {'rows': [conversation('c-del', deleted=True)]}, {'id': 'c-del'}),
        ('detailread-bridge-live-target', {'rows': [deleted_bridge, live]}, {'id': 'c-donor'}),
        (
            'detailread-bridge-two-hops',
            {
                'rows': [
                    conversation('c-a', deleted=True, sync_merged_into='c-b'),
                    conversation('c-b', deleted=True, sync_merged_into='c-live'),
                    live,
                ]
            },
            {'id': 'c-a'},
        ),
        (
            'detailread-bridge-deleted-target',
            {'rows': [deleted_bridge, conversation('c-live', deleted=True)]},
            {'id': 'c-donor'},
        ),
        ('detailread-bridge-missing-target', {'rows': [deleted_bridge]}, {'id': 'c-donor'}),
        (
            'detailread-bridge-tombstoned-target',
            {'rows': [deleted_bridge, live], 'tombstones': ['c-live']},
            {'id': 'c-donor'},
        ),
        (
            'detailread-bridge-tombstoned-donor',
            {'rows': [deleted_bridge, live], 'tombstones': ['c-donor']},
            {'id': 'c-donor'},
        ),
        (
            'detailread-bridge-foreign-owner',
            {'rows': [deleted_bridge, conversation('c-live', owner_uid=OTHER)]},
            {'id': 'c-donor'},
        ),
        (
            'detailread-bridge-id-mismatch',
            {'rows': [deleted_bridge, {**conversation('c-live', id='c-other'), '$doc': 'c-live'}]},
            {'id': 'c-donor'},
        ),
        (
            'detailread-bridge-cycle',
            {
                'rows': [
                    conversation('c-a', deleted=True, sync_merged_into='c-b'),
                    conversation('c-b', deleted=True, sync_merged_into='c-a'),
                ]
            },
            {'id': 'c-a'},
        ),
        (
            'detailread-bridge-recording-target',
            {'rows': [deleted_bridge, conversation('c-live', recording=True, status='in_progress')]},
            {'id': 'c-donor'},
        ),
        (
            'detailread-bridge-target-without-id',
            {'rows': [deleted_bridge, {'$doc': 'c-live', **{k: v for k, v in live.items() if k != 'id'}}]},
            {'id': 'c-donor'},
        ),
        (
            'detailread-locked-unpaid',
            {'rows': [conversation('c-lock', is_locked=True)], 'subscription': 'unpaid'},
            {'id': 'c-lock'},
        ),
        (
            'detailread-locked-paid',
            {'rows': [conversation('c-lock', is_locked=True)], 'subscription': 'paid'},
            {'id': 'c-lock'},
        ),
        (
            'detailread-locked-subscription-error',
            {'rows': [conversation('c-lock', is_locked=True)], 'subscription': 'error'},
            {'id': 'c-lock'},
        ),
        (
            'detailread-locked-paid-processing-deferred',
            {'rows': [conversation('c-lock', is_locked=True, processing_deferred=True)], 'subscription': 'paid'},
            {'id': 'c-lock'},
        ),
        ('detailread-source-omi-match', {'rows': [live]}, {'id': 'c-live', 'source': 'omi'}),
        (
            'detailread-source-omi-mismatch',
            {'rows': [conversation('c-live', source='phone')]},
            {'id': 'c-live', 'source': 'omi'},
        ),
        ('detailread-source-other', {'rows': [live]}, {'id': 'c-live', 'source': 'phone'}),
        ('detailread-source-other-missing', {'rows': [live]}, {'id': 'c-absent', 'source': 'phone'}),
        (
            'detailread-photos',
            {'rows': [photo_row], 'photos': {'c-photos': [{'id': 'p1', 'base64': 'AAAA', 'description': 'synthetic'}]}},
            {'id': 'c-photos'},
        ),
        ('detailread-photos-marker-false', {'rows': [live]}, {'id': 'c-live'}),
        (
            'detailread-photos-legacy-empty',
            {'rows': [{k: v for k, v in photo_row.items() if k != 'has_photos'}]},
            {'id': 'c-photos'},
        ),
    ]


def segment(sid, start, end, text, **extra):
    row = {'id': sid, 'start': start, 'end': end, 'text': text, 'speaker': 'SPEAKER_00', 'is_user': False}
    row.update(extra)
    return row


def live_row(**fields):
    row = conversation(
        'c-live',
        v3_derived=True,
        status='in_progress',
        kind='conversation',
        language='en',
        uses_custom_stt=False,
        private_cloud_sync_enabled=False,
        v3_recording_ids=['r1', 'r2'],
        transcript_segments=[
            segment(U1, 0, 1.5, 'Plain "quoted" \\ text\tand é😀 '),
            segment(U2, 1.5, 2.0, 'Second', speaker_match_scores={'a': 0.30000000000000004, 'b': 1e-05}),
            segment(U3, 2.0, 1e16 / 1e16 + 2.25, 'Third', meta={'z': None, 'y': [1, 2.5, True], 'at': T0}),
        ],
        user_corrections=[{'segment_id': U1, 'text': 'fixed', 'at': T0}],
    )
    row.update(fields)
    return row


def cached_summary(row, count, structured, *, recording_count=None, coverage=None, input_override=None):
    covered = {**row, 'transcript_segments': row['transcript_segments'][:count]}
    covered['finished_at'] = coverage or row['finished_at']
    entry = {
        'segments': count,
        'coverage': coverage or row['finished_at'],
        'ciphertext': structured if isinstance(structured, str) else encrypt(json.dumps(structured), UID),
    }
    if recording_count is not None:
        entry['recording_count'] = recording_count
        covered['v3_recording_ids'] = row['v3_recording_ids'][:recording_count]
    entry['input'] = input_override or processing._live_summary_fingerprint(covered)
    return entry


def finish_cases():
    good = {'title': 'Live', 'overview': 'Live overview so far.', 'sections': []}
    base = live_row()
    early = base['started_at'] + timedelta(seconds=1.75)
    cases = []

    def add(name, row, live_recap):
        cases.append((name, row, live_recap))

    add('detailread-live-recap-member', {**base, 'v3_live_summary': cached_summary(base, 3, good)}, True)
    add('detailread-live-recap-non-member', {**base, 'v3_live_summary': cached_summary(base, 3, good)}, False)
    add(
        'detailread-live-recap-recording-count',
        {**base, 'v3_live_summary': cached_summary(base, 3, good, recording_count=1)},
        True,
    )
    add(
        'detailread-live-recap-bad-recording-count',
        {**base, 'v3_live_summary': {**cached_summary(base, 3, good), 'recording_count': 3}},
        True,
    )
    add(
        'detailread-live-recap-strict-append',
        {**base, 'v3_live_summary': cached_summary(base, 2, good, coverage=early)},
        True,
    )
    late = base['started_at'] + timedelta(seconds=10)
    add(
        'detailread-live-recap-append-before-boundary',
        {**base, 'v3_live_summary': cached_summary(base, 2, good, coverage=late)},
        True,
    )
    add('detailread-live-recap-append-same-finish', {**base, 'v3_live_summary': cached_summary(base, 2, good)}, True)
    add(
        'detailread-live-recap-coverage-after-finish',
        {
            **base,
            'v3_live_summary': cached_summary(base, 3, good, coverage=base['finished_at'] + timedelta(microseconds=1)),
        },
        True,
    )
    add(
        'detailread-live-recap-stale-input',
        {**base, 'v3_live_summary': cached_summary(base, 3, good, input_override='0' * 64)},
        True,
    )
    add(
        'detailread-live-recap-corrupt-ciphertext',
        {**base, 'v3_live_summary': cached_summary(base, 3, 'bm90LWEtcmVhbC1lbnZlbG9wZQ==')},
        True,
    )
    add(
        'detailread-live-recap-not-present',
        {**base, 'v3_live_summary': cached_summary(base, 3, {'title': 'x', 'overview': '  '})},
        True,
    )
    add('detailread-live-recap-not-dict', {**base, 'v3_live_summary': cached_summary(base, 3, ['overview'])}, True)
    add(
        'detailread-live-recap-locked',
        {**live_row(is_locked=True), 'v3_live_summary': cached_summary(base, 3, good)},
        True,
    )
    add(
        'detailread-live-recap-count-too-big',
        {**base, 'v3_live_summary': {**cached_summary(base, 3, good), 'segments': 4}},
        True,
    )
    add(
        'detailread-live-recap-count-float',
        {**base, 'v3_live_summary': {**cached_summary(base, 3, good), 'segments': 3.0}},
        True,
    )
    binding = live_row(v3_native_manual_binding={'recording_id': 'r1', 'stop': True}, manual_end=True, kind=None)
    add('detailread-live-recap-binding', {**binding, 'v3_live_summary': cached_summary(binding, 3, good)}, True)
    legacy = live_row(
        summary_covers_through=T0,
        structured={
            'title': 'Live',
            'overview': 'Edited',
            'sections': [{'heading': 'H', 'body_markdown': 'B'}],
            'note_claims': [],
        },
    )
    add('detailread-legacy-recap-redaction', legacy, False)
    add('detailread-legacy-recap-member-kept', legacy, True)
    add('detailread-legacy-recap-notes-written', {**legacy, 'v3_notes_written': True}, False)
    return cases


def notes_bodies():
    return [
        ('plain-citation', f'We agreed on the plan ({U1}).'),
        ('two-citations', f'Budget approved ({U1}, {U2}) and shipped ({U3}).'),
        ('unknown-uuid', f'Mentioned ({UNKNOWN}) once.'),
        ('mixed-known-unknown', f'Both ({U1}; {UNKNOWN}) here'),
        ('mixed-prose', f'Keep (see {U1}) prose.'),
        ('adjacent-removals', f'Ends here ({U1}) ({U2}).'),
        ('word-gap', f'alpha({U1}) beta'),
        ('nested', f'Outer (inner ({U1})) text.'),
        ('nested-prose', f'Outer (note, ({U1})) text.'),
        ('after-bracket', f'[label]({U1}) stays'),
        ('inside-bracket', f'[see ({U1})] stays'),
        ('fullwidth-bracket', f'【ref ({U1})】 and ({U2})'),
        ('inline-code', f'Code `({U1})` and ({U2}).'),
        ('double-tick', f'``tick ` ({U1})`` then ({U2})'),
        ('fenced-code', f'Intro ({U1})\n```\nfenced ({U2})\n```\nOutro ({U3})'),
        ('unclosed-fence', f'```py\nnever closed ({U1})'),
        ('tilde-fence', f'  ~~~~\n({U1})\n  ~~~~~ \nafter ({U2})'),
        ('multiline', f'Line one ({U1})\nLine two ({U2}),\n'),
        ('uppercase-uuid', f'Upper ({U1.upper()}).'),
        ('only-citation', f'({U1})'),
        ('unicode-words', f'café({U1}) naïve'),
        ('semicolon-tail', f'List ({U1});'),
        ('no-uuid', 'Nothing to repair (here).'),
        ('existing-sources', f'Has sources ({U2}).'),
        ('blank-run', f'a \t({U1})\t b'),
    ]


def notes_cases():
    segments = [segment(U1, 0, 1, 'a'), segment(U2, 1, 2, 'b'), segment(U3, 2, 3, 'c'), {'id': 5}, 'not-a-dict']
    cases = []
    for name, body in notes_bodies():
        sections = [
            {
                'heading': 'Decisions',
                'body_markdown': body,
                'source_segment_ids': [U3, U2] if 'existing' in name else [],
            }
        ]
        sections.append({'heading': '', 'body_markdown': f'Side ({U3})', 'kind': 'side_notes'})
        overview = router.render_sections_markdown(sections) if hasattr(router, 'render_sections_markdown') else None
        if overview is None:
            from utils.conversations.summary_selection import render_sections_markdown

            overview = render_sections_markdown(sections)
        row = conversation(
            'c-notes',
            v3_derived=True,
            v3_notes_written=True,
            transcript_segments=segments,
            structured={'title': 'Notes', 'overview': '  ' + overview + '\n', 'sections': sections},
        )
        cases.append(('detailread-citation-' + name, row))
    unwritten = conversation('c-notes', v3_derived=True, structured={'sections': [{'body_markdown': f'x ({U1})'}]})
    cases.append(('detailread-citation-notes-unwritten', unwritten))
    return cases


def cohort_cases():
    return [
        ('member', UID, f'uid:{UID}'),
        ('member-spaced', UID, f' UID: {UID} ,uid:{OTHER}'),
        ('non-member', UID, f'uid:{OTHER}'),
        ('empty', UID, ''),
        ('pct-token', UID, f'uid:{UID},pct:50'),
        ('all', UID, 'all'),
        ('glob-member', UID, f'uid:{UID},uid:synthetic-*'),
        ('empty-value', UID, f'uid:{UID},uid:'),
        ('ramp-uid', '_ramp-x', 'uid:_ramp-x'),
        ('slash-uid', UID, f'uid:{UID},uid:a/b'),
        ('trailing-comma', UID, f'uid:{UID},'),
    ]


def dumps_cases():
    floats = [
        1.0,
        1.5,
        1e16,
        1e15,
        9999999999999998.0,
        123456789012345678.0,
        1e-05,
        0.0001,
        0.00012,
        0.30000000000000004,
        -0.0,
        0.0,
        5e-324,
        1.7976931348623157e308,
        2.5e-07,
        100.0,
        -1234.5678,
        1e22,
        1.2345e-100,
    ]
    return [
        ('floats', floats),
        ('ints', [0, -1, 2**53 + 1, -(2**62)]),
        ('strings', ['', 'plain', 'q"b\\s/', '\n\r\t\b\f\x00\x1f\x7f', 'é😀\u2028\uffff']),
        ('datetimes', [T0, T0.replace(microsecond=0), datetime(999, 1, 2, 3, 4, 5, 6, tzinfo=timezone.utc)]),
        ('bytes', [b"a'b", b'\x00\xff"', b'it\'s "q"', b'\t\n\r\\']),
        ('nested', {'b': [None, True, False, {'é': 1, 'Z': 2.0, 'a': []}], 'a': {}, '😀': 'x', 'A': None}),
    ]


def encode(value):
    if isinstance(value, bytes):
        return {'$b': base64.b64encode(value).decode()}
    if isinstance(value, datetime):
        return {'$t': value.isoformat().replace('+00:00', 'Z')}
    if isinstance(value, dict):
        return {k: encode(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [encode(v) for v in value]
    return value


def main():
    if not os.getenv('ENCRYPTION_SECRET', '').startswith('omi-synthetic-'):
        sys.exit('use the synthetic ENCRYPTION_SECRET from the docstring')
    out = {
        'secret': os.environ['ENCRYPTION_SECRET'],
        'owner': UID,
        'detail': [],
        'finish': [],
        'cohort': [],
        'notes': [],
    }
    for name, given, query in detail_cases():
        case = {'name': name, 'given': given, 'query': query}
        out['detail'].append({**encode(case), 'then': encode(run_detail(case))})
    os.environ['CONVERSATIONS_V3_LIVE_RECAP_COHORT'] = f'uid:{UID}'
    for name, row, live_recap in finish_cases():
        out['finish'].append(
            {'name': name, 'row': encode(row), 'live_recap': live_recap, 'then': encode(finish(row, live_recap))}
        )
    out['order'] = order_cases()
    for name, row in notes_cases():
        out['notes'].append({'name': name, 'row': encode(row), 'then': encode(finish(row, False))})
    for name, uid, raw in cohort_cases():
        os.environ['CONVERSATIONS_V3_LIVE_RECAP_COHORT'] = raw
        out['cohort'].append(
            {
                'name': 'detailread-cohort-' + name,
                'owner': uid,
                'cohort': raw,
                'then': v3_config.live_recap_enabled(uid),
            }
        )
    out['dumps'] = [
        {
            'name': 'detailread-dumps-' + name,
            'value': encode(value),
            'then': json.dumps(value, sort_keys=True, default=str),
        }
        for name, value in dumps_cases()
    ]
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'oracle.json')
    with open(path, 'w') as handle:
        json.dump(out, handle, indent=1, ensure_ascii=False, sort_keys=True)
        handle.write('\n')


if __name__ == '__main__':
    main()
