"""Naming-tap simulator: what one "name this speaker" tap does to a recording under three picker defaults.

The question (2026-12-15): should the conversation-detail picker default to naming the whole voice when the user
names an *unnamed* speaker? A user taps once per unnamed, resolved and placed voice: they pick that voice's first
unnamed line and name it with its true identity. Policies:

- ``line``: the selected line only (today's default, ``defaultApplyToSpeaker=false``);
- ``voice``: the whole voice, expanded the way the server's ``whole_recording`` edit expands it
  (``utils.recording_speakers.assign``): scoped lines through the product's own ``voice_segments``, across every
  row of the recording, and legacy unscoped lines by numeric ``speaker_id`` within the anchor's row;
- ``voice_guarded``: ``voice`` only when every line that expansion would write is unnamed, not the wearer, placed
  and resolved; otherwise ``line``.

Labels only: ``use_for_speech_training`` is false either way, so voice-profile training is out of scope. The
expansion here is pinned against the real ``assign`` in ``tests/unit/test_pipeline_lab_speaker_tapsim.py``.

A recording is ``{'key', 'rows': [{'id', 'transcript_segments': [...]}]}``. Segments carry production's fields
(``id``, ``speaker``, ``speaker_id``, ``speaker_id_scope``, ``is_user``, ``person_id``, ``audio_alignment``) plus
two lab-only fields: ``truth`` (``'user'`` or a person id) and ``words`` (a count). Scorecards hold counts only.
"""

from __future__ import annotations

import argparse
import copy
from typing import Iterable, Optional

from testing.pipeline_lab.speakers.corpus import load as load_corpus
from utils.live_speaker_carry import voice_segments
from utils.stt.speaker_identity import OMI_SPEAKER_ID_SENTINEL, canonical_speaker_label

POLICIES = ('line', 'voice', 'voice_guarded')
METRICS = (
    'taps',
    'fallbacks',
    'correct_named_words_added',
    'wrong_name_words',
    'overwritten_labels',
    'overwritten_correct_labels',
    'residual_unnamed_words',
    'residual_unnamed_true_speakers',
)


def label(segment: dict) -> Optional[str]:
    if segment.get('is_user'):
        return 'user'
    return segment.get('person_id') or None


def placed(segment: dict) -> bool:
    """Resolved to a diarizer voice and placed on the audio clock (not a batch gap, #28482, nor unplaced)."""
    return (
        segment.get('audio_alignment') != 'unplaced'
        and not str(segment.get('speaker') or '').startswith('BATCH_UNASSIGNED_')
        and segment.get('speaker_id') != OMI_SPEAKER_ID_SENTINEL
        and bool(segment.get('speaker'))
    )


def expand(rows: list[dict], row_id: str, segment_id: str, person: Optional[str] = None) -> list[tuple[str, str]]:
    """(row id, segment id) the server writes for a ``whole_recording`` edit naming one selected line ``person``.

    Like the server, a line already named to someone else or the wearer keeps its label (``_voice_lines``).
    """
    anchor_row = next(r for r in rows if r['id'] == row_id)
    segment = next(s for s in anchor_row['transcript_segments'] if s['id'] == segment_id)
    kept = {person, None, label(segment)}
    by_key = {(r['id'], s['id']): s for r in rows for s in r['transcript_segments']}
    return [
        key
        for key in _voice_lines(rows, anchor_row, segment)
        if key == (row_id, segment_id) or label(by_key[key]) in kept
    ]


def _voice_lines(rows: list[dict], anchor_row: dict, segment: dict) -> list[tuple[str, str]]:
    row_id, segment_id = anchor_row['id'], segment['id']
    scope = segment.get('speaker_id_scope')
    by_line = {s['id']: name for name, lines in voice_segments(anchor_row, scope).items() for s in lines}
    voice = by_line.get(segment_id)
    if voice:
        return [(r['id'], s['id']) for r in rows for s in voice_segments(r, scope).get(voice, [])]
    if not scope:  # legacy row: every unscoped line in this row with the same numeric id
        return [
            (row_id, s['id'])
            for s in anchor_row['transcript_segments']
            if not s.get('speaker_id_scope') and s.get('speaker_id') == segment.get('speaker_id')
        ]
    return [(row_id, segment_id)]


def _voice_key(row_id: str, segment: dict):
    scope = segment.get('speaker_id_scope')
    if scope:
        return ('scoped', scope, canonical_speaker_label(str(segment.get('speaker') or '')))
    return ('legacy', row_id, segment.get('speaker_id'))


def _lines(recording: dict) -> Iterable[tuple[str, dict]]:
    for row in recording['rows']:
        for segment in row['transcript_segments']:
            yield row['id'], segment


def simulate(recording: dict, policy: str) -> dict:
    """Tap once per unnamed placed voice, in order of first appearance; return the policy's counts."""
    if policy not in POLICIES:
        raise ValueError(f'unknown policy {policy!r}')
    rows = copy.deepcopy(recording['rows'])
    by_id = {(r['id'], s['id']): s for r in rows for s in r['transcript_segments']}
    card = dict.fromkeys(METRICS, 0)
    voices = list(dict.fromkeys(_voice_key(rid, s) for rid, s in _lines({'rows': rows}) if placed(s)))
    for voice in voices:
        anchor = next(
            (
                (rid, s)
                for rid, s in _lines({'rows': rows})
                if placed(s) and label(s) is None and _voice_key(rid, s) == voice
            ),
            None,
        )
        if anchor is None:  # already named (before, or by an earlier tap's spread): no tap
            continue
        row_id, segment = anchor
        identity = segment['truth']
        targets = [(row_id, segment['id'])]
        if policy != 'line':
            expanded = expand(rows, row_id, segment['id'], identity)
            # The app's guard reads every line of the voice, before the server's own filter.
            whole = _voice_lines(rows, next(r for r in rows if r['id'] == row_id), segment)
            guarded_ok = all(
                label(by_id[t]) is None and not by_id[t].get('is_user') and placed(by_id[t]) for t in whole
            )
            if policy == 'voice' or guarded_ok:
                targets = expanded
            else:
                card['fallbacks'] += 1
        card['taps'] += 1
        for key in dict.fromkeys(targets):
            line = by_id[key]
            before = label(line)
            if before == identity:
                continue
            words = line.get('words', 1)
            if before is not None:
                card['overwritten_labels'] += 1
                card['overwritten_correct_labels'] += before == line['truth']
            if identity == line['truth']:
                card['correct_named_words_added'] += words
            else:
                card['wrong_name_words'] += words
            line['is_user'] = identity == 'user'
            line['person_id'] = None if identity == 'user' else identity
    residual = [s for _, s in _lines({'rows': rows}) if label(s) is None]  # gaps included: no tap reaches them
    card['residual_unnamed_words'] = sum(s.get('words', 1) for s in residual)
    card['residual_unnamed_true_speakers'] = len({s['truth'] for s in residual})
    return card


def scorecard(recordings: list[dict]) -> dict[str, dict[str, dict]]:
    """{recording key: {policy: counts}} plus a ``pooled`` row (sums)."""
    table = {r['key']: {p: simulate(r, p) for p in POLICIES} for r in recordings}
    table['pooled'] = {p: {m: sum(table[k][p][m] for k in list(table)) for m in METRICS} for p in POLICIES}
    return table


def render(table: dict[str, dict[str, dict]]) -> str:
    short = ('taps', 'fallbk', 'correct+', 'wrong', 'overwr', 'ovr_ok', 'resid_w', 'resid_spk')
    head = f"{'recording':<44} {'policy':<14}" + ''.join(f'{h:>10}' for h in short)
    out = [head, '-' * len(head)]
    for key, policies in table.items():
        for policy, card in policies.items():
            out.append(f'{key:<44} {policy:<14}' + ''.join(f'{card[m]:>10}' for m in METRICS))
    return '\n'.join(out)


# --- fixtures -------------------------------------------------------------------------------------------------


def seg(sid, voice, truth, words=10, *, scope='final:batch:r', name=None, wearer=False, unplaced=False, gap=False):
    return {
        'id': sid,
        'speaker': f'BATCH_UNASSIGNED_{sid}' if gap else f'SPEAKER_{voice:02d}',
        'speaker_id': OMI_SPEAKER_ID_SENTINEL if gap else voice,
        'speaker_id_scope': scope,
        'is_user': wearer,
        'person_id': name,
        'audio_alignment': 'unplaced' if unplaced else None,
        'truth': truth,
        'words': words,
    }


def fixtures() -> list[dict]:
    def one(key, segments, *more):
        return {'key': key, 'rows': [{'id': 'c0', 'transcript_segments': segments}, *more]}

    return [
        one('clean_single_voice', [seg('a1', 1, 'p-a'), seg('u1', 0, 'user', wearer=True), seg('a2', 1, 'p-a')]),
        one('merged_two_people', [seg('a1', 1, 'p-a'), seg('b1', 1, 'p-b'), seg('a2', 1, 'p-a'), seg('b2', 1, 'p-b')]),
        one(
            'partially_named_voice',
            [seg('a1', 1, 'p-a'), seg('a2', 1, 'p-a', name='p-a'), seg('a3', 1, 'p-a')],
            # A sibling row of the same recording, outside the preview: a merged B line the user already named.
            {'id': 'c1', 'transcript_segments': [seg('b1', 1, 'p-b', name='p-b'), seg('a4', 1, 'p-a')]},
        ),
        one('voice_mixes_wearer', [seg('a1', 1, 'p-a'), seg('u1', 1, 'user', wearer=True), seg('a2', 1, 'p-a')]),
        one('one_person_four_voices', [seg(f'a{v}{n}', v, 'p-a') for v in range(1, 5) for n in range(2)]),
        one(
            'unplaced_gap_lines',
            [
                seg('a1', 1, 'p-a'),
                seg('a2', 1, 'p-a', unplaced=True),
                seg('g1', 0, 'p-a', gap=True),
                seg('a3', 1, 'p-a'),
            ],
        ),
        one(
            'legacy_unscoped_reused_id',
            [
                seg('a1', 1, 'p-a', scope=None),
                seg('b1', 1, 'p-b', scope=None, name='p-b'),
                seg('a2', 1, 'p-a', scope=None),
                seg('g1', 0, 'p-a', scope=None, gap=True),
            ],
        ),
    ]


def corpus_recordings(name: str) -> list[dict]:
    """Oracle diarization from a public corpus: one line per truth turn, one voice per truth speaker, the wearer
    pre-named (as wearer detection would). A floor: every policy should be clean here."""
    recordings = []
    for conversation in load_corpus(name).conversations():
        truth, words = conversation.truth or {}, (conversation.words or {}).get('words') or []
        identities, voices, segments = truth.get('identities') or {}, {}, []
        for n, turn in enumerate(truth.get('turns') or []):
            speaker = turn['speaker']
            voice = voices.setdefault(speaker, len(voices))
            identity = identities.get(speaker) or f'new:{speaker}'
            count = sum(turn['start'] <= (w['start'] + w['end']) / 2 < turn['end'] for w in words)
            segments.append(seg(f't{n}', voice, identity, count, scope='oracle', wearer=identity == 'user'))
        recordings.append(
            {'key': f'{name}/{conversation.key}', 'rows': [{'id': 'c0', 'transcript_segments': segments}]}
        )
    return recordings


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog='tapsim', description=__doc__.split('\n\n')[0])
    parser.add_argument('--corpus', action='append', default=[], help='also run a corpus with oracle diarization')
    args = parser.parse_args(argv)
    print(render(scorecard(fixtures())))
    for name in args.corpus:
        print()
        print(render(scorecard(corpus_recordings(name))))
    return 0
