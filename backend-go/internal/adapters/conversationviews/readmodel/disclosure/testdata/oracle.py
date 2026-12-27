"""Write oracle.json: Python's own project_card and pairing_allows answers over synthetic cards.

Run from backend/ (every value is invented; the secret is synthetic):

    ENCRYPTION_SECRET=omi-synthetic-test-secret-0123456789abcdef \
        PYTHONPATH=. .venv/bin/python \
        ../backend-go/internal/adapters/conversationviews/readmodel/disclosure/testdata/oracle.py [COUNT] [SEED] [OUT]

Each case is one card over random recordings: claims, deleted intervals, merges, markers, locks,
purges, untrusted clocks and broken fields, from a seeded generator. The store is in memory and
applies the field mask. WRITTEN is a document's own revision, which no mask returns. `then` is null where Python answers 404, {"whole": true} where it returns
the stored card itself, else the reduced card. `listed` is what without_named_lines makes of the stored card alone, null
where that is the card itself. `undecoded`: its lines could not be decoded. Datetimes are {"$t": RFC 3339}.
"""

import copy
import json
import os
import random
import sys
from datetime import datetime, timedelta, timezone

from database.conversation_disclosure import CLEAN_OF, UNMARKED, UndecodedLines
from utils.conversations import media_disclosure

UID = 'synthetic-uid-1'
T0 = datetime(2026, 12, 1, 10, 0, 0, 250000, tzinfo=timezone.utc)
WRITTEN = '$written'
LENGTH = 60


class Snap:
    def __init__(self, ref, data):
        self.reference, self.exists, self._data = ref, data is not None, data
        self.update_time = (ref.store.get(ref._path) or {}).get(WRITTEN)

    def to_dict(self):
        return copy.deepcopy(self._data)


class Ref:
    def __init__(self, store, path):
        self.store, self._path = store, path

    def collection(self, name):
        return Ref(self.store, self._path + (name,))

    document = collection

    @property
    def id(self):
        return self._path[-1]

    @property
    def path(self):
        return '/'.join(self._path)

    def get(self, **_):
        return Snap(self, self.store.get(self._path))


class Client(Ref):
    def __init__(self, store):
        super().__init__(store, ())

    def get_all(self, refs, field_paths=None, **_):
        for ref in refs:
            data = self.store.get(ref._path)
            yield Snap(ref, None if data is None else {k: v for k, v in data.items() if k in field_paths})


def at(seconds):
    return T0 + timedelta(seconds=seconds)


def stamp(rng, seconds):
    """A stored time in the forms writers used, now and then one that cannot be read."""
    kind = rng.random()
    if kind < 0.96:
        return at(seconds)
    if kind < 0.99:
        return at(seconds).isoformat()
    return rng.choice([None, '', 'soon', at(seconds).isoformat().replace('+00:00', 'Z'), at(seconds).timestamp(), True])


def edges(rng, inside=True):
    """Two moments on a coarse grid, so windows often touch, coincide and leave gaps."""
    grid = [0, 0, 10, 20, 20.5, 30, 40, 50, LENGTH, LENGTH] if inside else [-20, -5, 0, 10, 20, 30, 45, LENGTH, 70, 90]
    a, b = rng.choice(grid), rng.choice(grid)
    return (a, b) if a <= b or rng.random() < 0.02 else (b, a)


def claim(rng, cid, window):
    out = {'conversation_id': cid, 'start': stamp(rng, window[0]), 'end': stamp(rng, window[1])}
    if rng.random() < 0.02:
        out.pop(rng.choice(sorted(out)))
    return out


def recording(rng, others):
    row = {'recording': True, 'started_at': at(0), 'finished_at': at(LENGTH)}
    shape = rng.random()
    if shape < 0.35:
        row['claims'] = [claim(rng, 'c', (0, LENGTH))]
    elif shape < 0.93:
        row['claims'] = [claim(rng, 'c', edges(rng)) for _ in range(rng.choice([0, 1, 2, 2, 3]))]
    elif shape < 0.96:
        row['claims'] = rng.choice([None, 'x', ['x'], [{'conversation_id': 'a/b'}]])
    for _ in range(rng.choice([0, 0, 0, 1, 2])):
        if isinstance(row.get('claims'), list):
            row['claims'].append(claim(rng, rng.choice(others), edges(rng, inside=False)))
    if rng.random() < 0.3:
        row['deleted_spans'] = [
            {'start': stamp(rng, a), 'end': stamp(rng, b)}
            for a, b in (edges(rng, inside=False) for _ in range(rng.choice([0, 1, 1, 2])))
        ]
    if rng.random() < 0.12:
        a, b = edges(rng, inside=False)
        row.update(started_at=stamp(rng, a), finished_at=stamp(rng, b))
        row[rng.choice(['v3_audio_erased', 'v3_audio_purge_pending', 'is_locked', 'deleted'])] = True
    if rng.random() < 0.06:
        row['capture_time_trust'] = 'untrusted'
        row['client_device_id'] = rng.choice(['Device-A', ' device-b ', '', None])
    if rng.random() < 0.05:
        row.update(rng.choice([
            {'recording': False}, {'recording': 1}, {'id': 'other'}, {'owner_uid': 'other'}, {'owner_uid': UID},
            {'v3_claims_transferred_to': 'z'}, {'pre_pairing_quarantined': True}, {'deleted_spans': None}, {'manual_end': True},
        ]))  # fmt: skip
    return row


def lines(rng):
    if rng.random() < 0.1:
        return []  # a Finish with no speech, or a card that lost its lines
    out = []
    for n, start in enumerate([0, 10, 20, 30, 40, 50]):
        if rng.random() < 0.25:
            continue
        a, b = start + rng.choice([0, 0, 0.5]), start + rng.choice([5, 9.5, 10, 10, 10.005])
        if rng.random() < 0.05:
            b = a
        line = {'id': f's{n}', 'start': float(a), 'end': float(b), 'text': f'Synthetic line {n}.', 'speaker': 'SPEAKER_00',
                'is_user': n % 2 == 0, 'person_id': None, 'stt_provider': 'synthetic'}  # fmt: skip
        if rng.random() < 0.02:
            line['end'] = rng.choice([None, 'x', True, 70, -1, start])
        out.append(line)
    return out


def user(rng):
    kind = rng.random()
    early, late = at(-3600), at(3600)
    if kind < 0.6:
        return {'created_at': early}
    hashed = media_disclosure.pairing.hash_device_key('Device-A')
    return rng.choice([
        {'created_at': late},
        {'created_at': at(14 * 60)},
        {'created_at': late, 'first_pairing_seen_at': early},
        {'created_at': early, 'first_device_paired_at': late},
        {'created_at': late, 'paired_pendants': {hashed: {'first_paired_at': early}}},
        {'created_at': early, 'paired_pendants': {'device-b': {'first_paired_at': late}, 'x': {'first_paired_at': early}}},
        {'created_at': early.isoformat(), 'paired_pendants': {'x': {'first_paired_at': 'soon'}, 'y': None}},
    ])  # fmt: skip


def scenario(rng):
    store, marked = {('users', UID): user(rng)}, set()
    others, ids = ['n1', 'n2', 'n3'], []
    for n in range(rng.choice([1, 1, 1, 2, 2, 3])):
        rid = f'r{n}'
        ids.append(rid)
        if rng.random() < 0.04:
            if rng.random() < 0.4:
                marked.add(rid)
            continue
        row = recording(rng, others)
        if rng.random() < 0.15:
            # A merge: the absorbed row names a survivor, whose lineage usually names it back.
            target = f'm{n}'
            absorbed = {'recording': True, 'deleted': True, 'sync_merged_into': target}
            if rng.random() < 0.15:
                absorbed.update(rng.choice([
                    {'deleted': False}, {'deleted_spans': [{'start': at(0), 'end': at(1)}]},
                    {'v3_claims_transferred_to': target}, {'v3_claims_transferred_to': 'z'}, {'sync_merged_into': rid},
                    {'sync_merged_into': 'missing'}, {'sync_merged_into': 'a/b'}, {'is_locked': True},
                ]))  # fmt: skip
            row.setdefault('sync_merged_from', rng.choice([[rid], [rid], [rid], [rid, 'q'], [], ['a/b', rid], None]))
            row['id'] = target
            store[('users', UID, 'conversations', target)], row = row, absorbed
        store[('users', UID, 'conversations', rid)] = {'id': rid, **row}
        if rng.random() < 0.03:
            marked.add(rid)
    marked.update(cid for cid in others if rng.random() < 0.25)
    for cid in sorted(marked):
        store[('users', UID, 'deleted_conversations', cid)] = {'deleted_at': T0}
    card = {
        'id': 'c', 'created_at': at(1), 'started_at': at(0), 'finished_at': at(LENGTH), 'status': 'completed',
        'source': 'omi', 'discarded': False, 'v3_derived': True, 'language': 'en', 'v3_recording_ids': ids,
        'structured': {'title': 'Synthetic title', 'overview': 'Synthetic overview.'}, 'transcript_segments': lines(rng),
        'tile_state': rng.choice(['live', 'transcribing', 'writing', 'done']),
    }  # fmt: skip
    if not card['transcript_segments']:
        quiet = {'title': 'No speech detected'}
        card['structured'] = rng.choice([
            quiet, quiet, quiet, {**quiet, 'overview': '', 'emoji': 'x', 'sections': []}, card['structured'],
            {**quiet, 'overview': 'Synthetic.'}, {**quiet, 'action_items': [{'description': 'Synthetic.'}]}, {}, None,
        ])  # fmt: skip
        if rng.random() < 0.1:
            card['apps_results'] = rng.choice([[], [{'app_id': 'synthetic', 'content': 'Synthetic.'}]])
    if rng.random() < 0.06:
        card.update(rng.choice([
            {'started_at': None}, {'finished_at': at(0)}, {'v3_recording_ids': None}, {'v3_recording_ids': []},
            {'v3_recording_ids': 'r0'}, {'v3_recording_ids': ['c']}, {'v3_recording_ids': [1]}, {'transcript_segments': None},
            {'capture_time_trust': 'untrusted'}, {'v3_audio_erased': True}, {'v3_audio_purge_pending': True},
            {'capture_time_trust': 'untrusted', 'started_at': None, 'finished_at': None},
            {'visibility': 'public', 'recording': False},
        ]))  # fmt: skip
    return store, card


def beside(rng):
    """A card next to a deletion on its own recording, written again without the deleted words or not yet."""
    store, removed = {('users', UID): {'created_at': at(-3600)}}, []
    ids = ['r0', 'r1'] if rng.random() < 0.3 else ['r0']
    for rid in ids:
        a, b = rng.choice([(40, LENGTH), (0, 10), (20, 30), (20, 40), (10, 20)])
        spans = [{'conversation_id': 'gone', 'start': stamp(rng, a), 'end': stamp(rng, b)}]
        removed.append((a, b))
        if rng.random() < 0.3:
            a2, b2 = rng.choice([(a, b), (50, 55)])
            other = rng.choice(['gone', 'later', None, '', 'a/b', 7])
            spans.append({'conversation_id': other, 'start': at(a2), 'end': at(b2)})
            removed.append((a2, b2))
        claims = [claim(rng, 'c', w) for w in ((0, a), (b, LENGTH)) if w[0] < w[1] and rng.random() < 0.96]
        if rng.random() < 0.15:
            claims.append(claim(rng, rng.choice(['n1', 'n2']), edges(rng, inside=False)))
        store[('users', UID, 'conversations', rid)] = {
            'id': rid, 'recording': True, 'started_at': at(0), 'finished_at': at(LENGTH), 'claims': claims,
            'deleted_spans': spans, **({'is_locked': True} if rng.random() < 0.04 else {}),
        }  # fmt: skip
    if rng.random() < 0.3:
        store[('users', UID, 'deleted_conversations', 'n1')] = {'deleted_at': T0}
    # Mostly the lines the deletion left, now and then one it should have taken.
    kept = [
        line for line in lines(rng)
        if rng.random() < 0.03 or not any(line['start'] < b and line['start'] + 10 > a for a, b in removed)
    ]  # fmt: skip
    notes = {
        'title': 'Synthetic title', 'overview': 'Synthetic overview.', 'emoji': 'x', 'category': 'work',
        'sections': [{'title': 'Synthetic', 'content': 'Synthetic.'}], 'action_items': [{'description': 'Synthetic.'}],
        'events': [], 'key_claims': ['Synthetic.'],
    }  # fmt: skip
    card = {
        'id': 'c', 'created_at': at(1), 'started_at': at(0), 'finished_at': at(LENGTH), 'status': 'completed',
        'source': 'omi', 'discarded': False, 'v3_derived': True, 'v3_recording_ids': ids, 'transcript_segments': kept,
        'structured': rng.choice([*[notes] * 6, {'title': 'Synthetic title'}, {}, None, 'x', ['x'], 7]), 'tile_state': 'done',
        CLEAN_OF: rng.choice([
            *[['gone']] * 4, *[['gone', 'later']] * 4, ['later'], [], None, 'gone',
            ['gone', None], ['gone', ''], ['gone', 'a/b'], ['gone', 7],
        ]),
    }  # fmt: skip
    if rng.random() < 0.2:
        a, b = rng.choice([(0, 5), (25, 35), (70, 80), (35, 25), (20, 20)])
        whose = rng.choice([*['gone'] * 6, None, '', 'a/b', 7])
        card[UNMARKED] = [{'conversation_id': whose, 'start': stamp(rng, a), 'end': stamp(rng, b)}]
    if rng.random() < 0.3:
        # Lines the card names by their ids, stored or not, now and then in no readable form.
        ids = rng.choice(
            [['s1'], ['s2', 's5'], ['gone-line'], ['s0', 's1', 's2', 's3', 's4', 's5'], [], [7], 's1', None]
        )
        a, b = rng.choice([(10, 20), (40, 45)])
        named = {'conversation_id': 'gone', 'ids': ids, 'start': stamp(rng, a), 'end': stamp(rng, b)}
        card[UNMARKED] = [*(card.get(UNMARKED) or []), named]
    if rng.random() < 0.06:
        card[UNMARKED] = rng.choice(['s1', '', 7, 0, True, {}, {'ids': ['s1']}, [], [None], ['s1'], None])
    if rng.random() < 0.06:
        card['transcript_segments'] = rng.choice([None, 'not decoded', {'parts': 2}, {}])
    elif rng.random() < 0.06:
        broken = rng.choice(
            [None, 's1', 7, {}, {'id': ['s1'], 'start': 1, 'end': 2}, {'id': None, 'text': 'Synthetic.'}]
        )
        card['transcript_segments'].insert(rng.choice([0, len(kept)]), broken)
    if rng.random() < 0.25:
        second = rng.choice(
            [0, 10, 25, 28, 40, 55, LENGTH, 65]
        )  # one word at a single instant, also on the edge of a cut
        card['transcript_segments'] = [
            *(card['transcript_segments'] if isinstance(card['transcript_segments'], list) else []),
            {'id': 'word', 'start': float(second), 'end': float(second), 'text': 'Synthetic.', 'speaker': 'SPEAKER_00'},
        ]
    if rng.random() < 0.1:
        card['v3_recording_ids'] = rng.choice([None, []])  # its own authority: only its own marks take lines from it
        card['finished_at'] = rng.choice([at(LENGTH), at(LENGTH), at(20), at(0), None])
    elif rng.random() < 0.06:
        for rid in card['v3_recording_ids']:  # no recording names it: an older card, or one the claims have not reached
            source = store[('users', UID, 'conversations', rid)]
            source['claims'] = [claim for claim in source['claims'] if claim.get('conversation_id') != 'c']
    return store, card


def odd_clock(rng, seconds):
    """A clock as text, in the forms Python's parser takes and in some it does not."""
    when = at(seconds)
    year, week, day = when.isocalendar()
    return rng.choice([
        when.isoformat(), f'{year}-W{week:02}-{day}T{when:%H:%M:%S}.250Z', f'{year}W{week:02}{day}T{when:%H%M%S}', f'{when:%Y%m%dT%H%M%S}Z',
        f'{when:%Y-%m-%d %H:%M:%S},5+0000', f'{when:%Y-%m-%dT%H}', f'{when:%Y-%m-%dT%H:%M}+00:00:30', f'{when:%Y-%m-%d}',
        f' {when.isoformat()} ', f'{when:%Y-%m-%dT}9:00:02', f'{when:%Y-%m-%dT%H:%M:%S}z', f'{when:%d.%m.%Y}', f'{when:%Y-%m-%dT%H:%M:%S}+0', '', 'soon',
    ])  # fmt: skip


def naming(rng):
    """A card that names deleted lines itself, mostly without recordings, with clocks of every kind and with none."""
    store, card = beside(rng)
    clocks = [at(0), at(LENGTH), at(20), None, 'none', 'text', at(0).timestamp()]
    for field, usual in (('started_at', at(0)), ('finished_at', at(LENGTH))):
        kind = rng.choice([usual, usual, usual, *clocks])
        if kind == 'none':
            card.pop(field)
        else:
            card[field] = odd_clock(rng, 0 if field == 'started_at' else LENGTH) if kind == 'text' else kind
    marks = []
    for _ in range(rng.choice([1, 1, 2])):
        ids = rng.choice(
            [['s1'], ['s2', 's5'], ['gone-line'], ['word'], [], [], ['s0', 's1', 's2', 's3', 's4', 's5'], []]
        )
        times = rng.choice(
            [
                {},
                {},
                {'start': at(20), 'end': at(30)},
                {'start': at(70), 'end': at(80)},
                {'start': at(LENGTH), 'end': at(75)},
                {'start': at(65), 'end': at(75)},
                {'start': at(0.3), 'end': at(1)},
                {'start': at(12), 'end': at(13)},
            ]
        )
        marks.append({'conversation_id': 'gone', **({'ids': ids} if ids else {}), **times})
    card[UNMARKED] = marks
    if rng.random() < 0.7:
        card['v3_recording_ids'] = rng.choice([None, []])
    if rng.random() < 0.5:
        card.update(
            user_title='Synthetic.', client_processing={'structure': {'title': 'Synthetic.'}}, live_summary={'x': 1}
        )
    stored = card['transcript_segments'] if isinstance(card['transcript_segments'], list) else []
    if rng.random() < 0.15 and (placed := [line for line in stored if isinstance(line, dict)]):
        # A line that ends before it starts, or of which nobody knows when it does.
        rng.choice(placed).update(rng.choice([{'start': 35.0, 'end': 15.0}, {'start': None}, {'start': True}]))
    if rng.random() < 0.3:
        # Offsets that no clock can hold: each reader has to compare the same numbers.
        a, b = rng.choice([(0.1, 0.1 + 0.2), (11.0, 12.0000001), (12.9999999, 14.0), (29.9999999, 31.0), (11.0, 12.0)])
        stored.append({'id': 'close', 'start': a, 'end': b, 'text': 'Synthetic.', 'speaker': 'SPEAKER_00'})
    if rng.random() < 0.05:
        card['recorded_start'] = at(0)
    if rng.random() < 0.05:
        card[UNMARKED] = rng.choice([[{}], ['bad'], 'broken', {'ids': ['s1']}, [{'ids': ['x']}]])
    if rng.random() < 0.1:
        # Nobody knows what its recording holds, and it ends before it starts.
        card.update(v3_recording_ids=['r9'], started_at=at(LENGTH), finished_at=at(0))
    return store, card


def merged(rng):
    """A card its owner made by hand of others, one of them a recording with a deletion of its own.

    The words of the others are its own by what the merge wrote down, as far as no deletion and no doubt reaches them.
    """
    store, card = beside(rng) if rng.random() < 0.7 else naming(rng)
    for path, source in store.items():
        # The recording claims only a part, so that what was merged in has time of its own.
        if path[2:3] == ('conversations',) and rng.random() < 0.7:
            source['claims'] = source['claims'][: rng.choice([0, 1, 1])]
    details, earlier = [], []
    for n in range(rng.choice([1, 2, 2, 3])):
        a, b = edges(rng)
        part = {'id': f'p{n}', 'started_at': stamp(rng, a), 'finished_at': stamp(rng, b)}
        kind = rng.choice([*['ordinary'] * 8, 'v3', 'v3', 'other'])
        if rng.random() < 0.2:
            earlier.append(f'q{n}')
            via = rng.choice([[], [], [f'q{n}'], ['x']])
            details.append({**part, 'speech': [{**part, 'id': f'q{n}', 'via': via, 'speech': kind}]})
        else:
            details.append({**part, 'speech': kind} if rng.random() < 0.97 else part)
        for rid in (f'p{n}', f'q{n}'):
            if rng.random() < 0.15:
                into = rng.choice([None, 'c', 'c', f'p{n}', 'elsewhere'])
                store[('users', UID, 'deleted_conversations', rid)] = {'deleted_at': T0, 'sync_merged_into': into}
            if rng.random() < 0.1:
                state = rng.choice(
                    [{}, {'deleted': True}, {'deleted': True, 'sync_merged_into': 'c'}, {'is_locked': True}]
                )
                store[('users', UID, 'conversations', rid)] = {'id': rid, **state}
    merge = {'source_conversation_ids': [detail['id'] for detail in details], 'source_details': details}
    if earlier:
        merge['earlier_source_ids'] = earlier
    if rng.random() < 0.05:
        merge.update(
            rng.choice([{'source_details': []}, {'source_conversation_ids': []}, {'earlier_source_ids': None}])
        )
    card.update(external_data={'merge_metadata': merge}, merge_target_job_id=rng.choice([*['job'] * 19, None]))
    return store, card


def encode(value):
    if isinstance(value, datetime):
        return {'$t': value.isoformat()}
    if isinstance(value, dict):
        return {k: encode(v) for k, v in value.items()}
    if isinstance(value, list):
        return [encode(v) for v in value]
    return value


def answer(store, card):
    client = Client(store)
    shown = not (card.get('v3_audio_erased') or card.get('v3_audio_purge_pending')) and media_disclosure.pairing_allows(
        UID, card, firestore_client=client
    )
    view = media_disclosure.project_card(UID, 'c', card, firestore_client=client, owner=True)
    if view is None:
        then = None
    elif view is card:
        then = {'whole': True}
    else:
        then = {'card': encode(dict(view))}
    listed = media_disclosure.without_named_lines(card)
    return {'allowed': shown, 'then': then, 'listed': None if listed is card else encode(dict(listed))}


def main(count=200, seed=9191, out=None):
    rng = random.Random(int(seed))
    cases = []
    makers = [make for make in (scenario, beside, naming, merged) for _ in range(int(count))]
    for make in makers:
        store, card = make(rng)
        for path, doc in store.items():
            if len(path) > 2 and rng.random() < 0.8:
                doc[WRITTEN] = at(rng.choice([70, 80, 900]))
        if rng.random() < 0.6:
            card['updated_at'] = stamp(rng, rng.choice([65, 500]))
        given = {'/'.join(path[2:]): encode(doc) for path, doc in store.items()}
        undecoded = make is not scenario and rng.random() < 0.15
        if undecoded:
            card['transcript_segments'] = UndecodedLines()
        cases.append({'store': given, 'card': encode(card), 'undecoded': undecoded, **answer(store, card)})
    path = out or os.path.join(os.path.dirname(os.path.abspath(__file__)), 'oracle.json')
    with open(path, 'w', encoding='utf-8') as handle:
        handle.write(
            '[\n' + ',\n'.join(json.dumps(case, sort_keys=True, separators=(',', ':')) for case in cases) + '\n]\n'
        )
    kinds = {}
    for case in cases:
        kind = 'hidden' if case['then'] is None else next(iter(case['then']))
        if kind == 'card':
            card = case['then']['card']
            blank, notes = {'title': '', 'overview': ''}, card.get('structured')
            named = isinstance(notes, dict) and notes.get('title')
            kind = (
                'cut'
                if card['structured'] == blank
                else 'cut, retold' if named and CLEAN_OF in case['card'] else 'text only'
            )
        kinds[kind] = kinds.get(kind, 0) + 1
    print(kinds, 'not allowed', sum(not case['allowed'] for case in cases))


if __name__ == '__main__':
    main(*sys.argv[1:])
