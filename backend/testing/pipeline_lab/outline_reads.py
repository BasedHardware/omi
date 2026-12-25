"""How many times the outline model reads each spoken token, before and after ``OMI_V3_OUTLINE_INCREMENTAL_PERCENT``.

    python -m testing.pipeline_lab.outline_reads [--json]
    python -m testing.pipeline_lab.outline_reads --live --days D1,D2,D3 --name NAME --budget-usd 0.30 \
        --llm-upstream URL --token-file FILE

Default: invented speech, a scripted model, no network, no store. Each stream is a list of builder passes; every pass
goes through the product's own ``service._outlines_by_lines`` and ``_derive_outline``, so prompts, reuse rules and
parsing are the real ones. The scripted model knows where the invented subjects change and answers for exactly the
lines it was sent, so ``same_cuts`` proves the merge keeps every boundary a perfect model finds. It says nothing
about how well a real model continues an outline: ``--live`` replays private corpus days through ``experiment`` (two
control arms for the noise floor, one incremental arm) and prints that scorecard.

Arms: ``repay`` is the builder with compact reuse off, ``main`` is what ships, ``incremental`` adds the switch.
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import json
import os
import random
import re
import sys
from collections import Counter
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence
from unittest import mock

from utils.conversations.v3 import outline, outline_incremental, service

AT = datetime(2026, 12, 7, 15, tzinfo=timezone.utc)
ARMS: dict[str, dict[str, str]] = {
    'repay': {'OMI_V3_OUTLINE_COMPACT_REUSE': 'off', 'OMI_V3_OUTLINE_INCREMENTAL_PERCENT': '0'},
    'main': {'OMI_V3_OUTLINE_COMPACT_REUSE': 'on', 'OMI_V3_OUTLINE_INCREMENTAL_PERCENT': '0'},
    'incremental': {'OMI_V3_OUTLINE_COMPACT_REUSE': 'on', 'OMI_V3_OUTLINE_INCREMENTAL_PERCENT': '100'},
}
WORDS_PER_MINUTE = 150
SUBJECT_MINUTES = 7
_VOICES = (('S1', 'SPEAKER_00'), ('S2', 'SPEAKER_01'))
_VOCABULARY = (
    'we should check the garden plan before friday because rain might reach lower beds and nobody has moved '
    'seedlings yet so maybe ask about compost delivery then paint fence order hinges share watering list with '
    'neighbours when they come back from market or else book hall early and print new signs for festival'
).split()


def approximate_tokens(text: str) -> int:
    """Words and punctuation marks: within a few percent of o200k_base on this English speech, with no download."""
    return len(re.findall(r'\w+|[^\w\s]', text))


def tokenizer() -> tuple[str, Callable[[str], int]]:
    """The provider family's tokenizer when its table is on disk or can be fetched, else the approximation."""
    try:
        import tiktoken

        encoding = tiktoken.get_encoding('o200k_base')
        return 'o200k_base', lambda text: len(encoding.encode(text, disallowed_special=()))
    except Exception:
        return 'approximate', approximate_tokens


# ---- invented streams ----------------------------------------------------------------------------------------


def speech(minutes: float, *, seed: int, offset: float = 0) -> list[dict[str, Any]]:
    """Alternating turns at a talking pace. ``truth`` is the subject the scripted model answers with."""
    rng = random.Random(seed)
    lines, at = [], offset * 60
    while at < (offset + minutes) * 60:
        words = rng.randint(6, 24)
        seconds = words * 60 / WORDS_PER_MINUTE
        text = ' '.join(rng.choice(_VOCABULARY) for _ in range(words)).capitalize() + '.'
        speaker = len(lines) % 2
        label, voice = _VOICES[speaker]
        start = AT + timedelta(seconds=round(at, 2))
        lines.append(
            {
                'start': start,
                'end': start + timedelta(seconds=round(seconds, 2)),
                'text': text,
                'speaker': label,
                'conversation_id': 'r1',
                'segment': {
                    'text': text,
                    'speaker': voice,
                    'speaker_id': speaker,
                    'is_user': not speaker,
                },
                'truth': int(at // (SUBJECT_MINUTES * 60)),
            }
        )
        at += seconds + 0.4
    return lines


def _until(lines, minute):
    return [line for line in lines if line['start'] < AT + timedelta(minutes=minute)]


def growing(minutes, step, *, seed) -> list[list[dict[str, Any]]]:
    lines = speech(minutes, seed=seed)
    return [_until(lines, minute) for minute in range(step, minutes + 1, step)]


def revised_tail(minutes, step, *, seed) -> list[list[dict[str, Any]]]:
    """The last two minutes of each pass are live words; the next pass holds their final transcript."""
    passes = growing(minutes, step, seed=seed)
    out = []
    for index, lines in enumerate(passes):
        edge = lines[-1]['start'] - timedelta(minutes=2)
        live = index < len(passes) - 1
        out.append([{**x, 'text': x['text'].lower().rstrip('.')} if live and x['start'] >= edge else x for x in lines])
    return out


def late_fill(minutes, step, *, seed) -> list[list[dict[str, Any]]]:
    """Two minutes early in the stretch arrive only with the last pass."""
    passes = growing(minutes, step, seed=seed)
    hole = AT + timedelta(minutes=15), AT + timedelta(minutes=17)
    return [[x for x in lines if not hole[0] <= x['start'] < hole[1]] for lines in passes[:-1]] + [passes[-1]]


def streams() -> dict[str, list[list[list[dict[str, Any]]]]]:
    """name -> stretches -> passes -> every line known at that pass."""
    return {
        'grow_2h_every_10min': [growing(120, 10, seed=1)],
        'grow_2h_every_3min': [growing(120, 3, seed=2)],
        'revised_tail_1h_every_6min': [revised_tail(60, 6, seed=3)],
        'late_fill_1h_every_10min': [late_fill(60, 10, seed=4)],
        'short_4min_once': [[speech(4, seed=10 + index)] for index in range(15)],
    }


# ---- scripted model ------------------------------------------------------------------------------------------

_SHOWN = re.compile(r'^\[L(\d+) \d\d:\d\d\] [^:]+: (.*)$', re.M)


def scripted_answer(messages: Iterable[tuple[str, str]], lines: Sequence[Mapping[str, Any]]) -> str:
    """One conversation per stretch, one section per invented subject, for the lines in the request only."""
    texts = [text for _, text in messages]
    shown = [int(number) for text in texts if text.startswith('Transcript:') for number, _ in _SHOWN.findall(text)]
    rule = next((m for text in texts if (m := re.search(r'"first_line": (\d+)\. Its title', text))), None)
    first = int(rule.group(1)) if rule else shown[0]
    subject = lines[first - 2]['truth'] if rule else None
    sections = []
    for number in range(first, shown[-1] + 1):
        if lines[number - 1]['truth'] != subject:
            subject = lines[number - 1]['truth']
            sections.append({'first_line': number, 'title': f'Subject {subject}'})
    entry = {'first_line': first, 'title': 'Garden planning', 'line': 'You planned the garden.', 'kind': 'conversation'}
    entry |= {'people': [], 'emoji': '🌱', 'sections': sections, 'resumes_previous': False}
    return json.dumps({'conversations': [{**entry, 'continues': True} if rule else entry]})


# ---- the product path ----------------------------------------------------------------------------------------


class _Evidence:
    def visited(self, derived):
        pass

    def labels(self, *args):
        return 'ready', 'other'


async def _run_stretch(passes, count, tally: Counter) -> list[tuple[int, int]]:
    """Every pass of one stretch in order, each on the rows the pass before it kept. Returns the final cuts."""
    cache: list[dict[str, Any]] = []
    previous = ''
    entries: list[dict[str, Any]] = []

    async def inline(pool, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    async def leased(uid, key, token, pool, fn, *args):
        return fn(*args)

    async def nothing(*args, **kwargs):
        return None

    async def utc(uid):
        return timezone.utc

    def model(uid, messages):
        nonlocal previous
        transcript = next(text for _, text in messages if text.startswith('Transcript:'))
        words = sum(count(text) for _, text in _SHOWN.findall(transcript))
        prefix = count(messages[0][1])
        total = sum(count(text) for _, text in messages)
        # What an always-warm provider cache would serve: the shared prefix and the repeated transcript head.
        head = os.path.commonprefix([previous, transcript])
        block = service.models.TRANSCRIPT_BREAKPOINT_CHARS
        warm = count(head[: len(head) // block * block]) if service.v3_outline_compact_reuse_enabled() else 0
        previous = transcript
        answer = scripted_answer(messages, lines)
        tally.update(
            calls=1, input=total, speech=words, line_marks=count(transcript) - words, prefix=prefix, warm=prefix + warm,
            rules_and_context=total - prefix - count(transcript), output=count(answer),
        )  # fmt: skip
        return answer

    with ExitStack() as patches:
        for target, name, value in (
            (service, 'run_blocking', inline),
            (service, 'leased_work', leased),
            (service, '_renew_lease', nothing),
            (service.models, 'outline', model),
            (service.store, 'outline_attempt', lambda *a, **k: True),
            (service.store, 'save_outline', lambda *a, **k: None),
            (service.capture_timezone, 'outline_timezone', utc),
            (service.owner_language, 'pin', nothing),
            (service.end_priority, 'before_model_call', nothing),
            (service.context, 'outline_sources', lambda uid, groups: ({}, [], [])),
        ):
            patches.enter_context(mock.patch.object(target, name, value))
        for lines in passes:
            stretch = {
                'key': 'stretch',
                'fingerprint': outline_incremental.marks(lines)[-1][1],
                'lines': lines,
                'end': lines[-1]['end'],
                'locked': False,
                'finished': True,
                'manual_end': False,
                'outline_ready': True,
            }
            outlines, cache = await service._outlines_by_lines(
                'lab', 'builder', 'token', [stretch], cache, {}, policy_name='key', silence_seconds=300,
                silence_gap=outline.SILENCE, cohesion=True, custom_timing=False, on_open=False, unlocked_page=None,
                retry_failed_outlines=False, preserve_open_cache=False, evidence=_Evidence(), flex_owner_deadline=None,
                clock=None, end_watch=None, derive=False,
            )  # fmt: skip
            cache = json.loads(json.dumps(cache, default=str))  # as the lease stores it
            entries = outlines[0]
    return [(entry['first_line'], s['first_line']) for entry in entries for s in entry['sections']]


def measure(passes_by_stretch, arm: str, count: Callable[[str], int]) -> dict[str, Any]:
    tally: Counter = Counter()
    cuts = []
    with mock.patch.dict(os.environ, ARMS[arm]):
        for passes in copy.deepcopy(passes_by_stretch):
            cuts.append(asyncio.run(_run_stretch(passes, count, tally)))
    final = [passes[-1] for passes in passes_by_stretch]
    spoken = sum(count(line['text']) for lines in final for line in lines)
    hours = sum((lines[-1]['end'] - lines[0]['start']).total_seconds() for lines in final) / 3600
    return {
        **tally,
        'spoken': spoken,
        'audio_hours': round(hours, 3),
        'input_per_audio_hour': round(tally['input'] / hours),
        # The two multipliers: speech alone, then everything the request carries.
        'speech_reads': round(tally['speech'] / spoken, 2),
        'input_multiplier': round(tally['input'] / spoken, 2),
        # Cached input costs a tenth. A floor on price: every reusable prefix is assumed warm.
        'priced_multiplier': round((tally['input'] - 0.9 * tally['warm']) / spoken, 2),
        'cuts': cuts,
    }


def benchmark(count: Callable[[str], int] | None = None) -> dict[str, Any]:
    name, count = ('given', count) if count else tokenizer()
    result: dict[str, Any] = {'tokenizer': name, 'streams': {}}
    for stream, passes in streams().items():
        rows = {arm: measure(passes, arm, count) for arm in ARMS}
        cuts = {arm: rows[arm].pop('cuts') for arm in ARMS}
        rows['incremental']['same_cuts'] = cuts['incremental'] == cuts['main']
        result['streams'][stream] = rows
    return result


def markdown(result: Mapping[str, Any]) -> str:
    head = (
        'stream',
        'arm',
        'calls',
        'input tokens / audio hour',
        'speech read',
        'all input',
        'priced, warm cache',
        'same cuts',
    )
    rows = ['| ' + ' | '.join(head) + ' |', '|---|---|' + '---:|' * (len(head) - 2)]
    for stream, arms in result['streams'].items():
        for arm, row in arms.items():
            rows.append(
                f"| {stream} | {arm} | {row['calls']} | {row['input_per_audio_hour']:,} | {row['speech_reads']}x "
                f"| {row['input_multiplier']}x | {row['priced_multiplier']}x | {row.get('same_cuts', '')} |"
            )
    return '\n'.join([f"Tokenizer: {result['tokenizer']}. Multipliers are per unique spoken token.", '', *rows])


# ---- real model, private corpus -----------------------------------------------------------------------------


def live(args: argparse.Namespace) -> int:
    """Two control arms and one incremental arm over the corpus days, then the lab's own scorecard."""
    from testing.pipeline_lab import experiment
    from testing.pipeline_lab.store import lab_root

    worktree = str(Path(__file__).resolve().parents[3])
    plan = {
        f'{args.name}-main': {'worktree': worktree, 'env': ARMS['main']},
        f'{args.name}-noise': {'worktree': worktree, 'env': ARMS['main']},
        f'{args.name}-incremental': {'worktree': worktree, 'env': ARMS['incremental']},
    }
    days = [day.strip() for day in args.days.split(',') if day.strip()]
    root = lab_root()
    manifest = experiment.run_experiment(
        root=root, name=args.name, plan=plan, days=days, budget_usd=args.budget_usd,
        llm_upstream=args.llm_upstream, token_file=args.token_file,
    )  # fmt: skip
    if manifest['status'] != 'ok':
        return 2
    main_arm, noise, incremental = plan
    card = experiment.compare(
        root=root, arms=[incremental], days=days, baseline=main_arm, noise_arm=noise, name=args.name
    )
    print(json.dumps(card) if args.json else experiment.format_markdown(card))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or '').split('\n')[0])
    parser.add_argument('--json', action='store_true')
    parser.add_argument('--live', action='store_true', help='replay private corpus days on a real model (costs money)')
    parser.add_argument('--days', help='comma-separated corpus days, with --live')
    parser.add_argument('--name', default='outline-reads', help='experiment name, with --live')
    parser.add_argument('--budget-usd', type=float, help='spend cap for each replay, with --live')
    parser.add_argument('--llm-upstream', help='LLM gateway URL, with --live')
    parser.add_argument('--token-file', type=Path, help='0600 gateway token file, with --live')
    args = parser.parse_args(argv)
    if args.live:
        if not (args.days and args.budget_usd and args.llm_upstream):
            parser.error('--live needs --days, --budget-usd and --llm-upstream')
        return live(args)
    result = benchmark()
    print(json.dumps(result, indent=2) if args.json else markdown(result))
    return 0


if __name__ == '__main__':
    sys.exit(main())
