"""``python -m testing.pipeline_lab retranscribe preview|score`` (registered in ``testing/pipeline_lab/cli.py``).

``score`` compares timed transcripts against other recorders of the same conversation
(``reference_score``); it reads only the files it is given and writes one private JSON of scores.

Exit codes follow the lab: 0 done (engine errors are counted, not fatal), 2 refusal or error, 3 transport
stop (five engine failures in a row), 4 spend stop (the budget refused the next reservation).
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from testing.pipeline_lab.retranscribe import engines, inputs, preview, reference_score
from testing.pipeline_lab.store import StoreRefused, atomic_write_json, private_dir


def add_parser(sub: Any, common: argparse.ArgumentParser) -> None:
    top = sub.add_parser(
        'retranscribe',
        parents=[common],
        help='re-transcription preview: a fresh engine vs production, for one owner (private outputs)',
    )
    top_sub = top.add_subparsers(dest='retranscribe_command', required=True)
    run = top_sub.add_parser(
        'preview',
        parents=[common],
        help='transcribe a window of recordings and write before/after outputs',
    )
    run.add_argument('--snapshot', required=True, help='snapshot directory (v3/recordings.jsonl)')
    run.add_argument('--audio-dir', required=True, help='directory of <recording id>.wav (16 kHz mono PCM16)')
    run.add_argument('--out', required=True, help='private output directory (created 0700, outside git)')
    run.add_argument('--start', help='ISO instant, inclusive (recorded_start); naive means UTC')
    run.add_argument('--end', help='ISO instant, exclusive (recorded_start)')
    run.add_argument('--limit', type=int, help='process at most N selected recordings (in start order)')
    run.add_argument('--engine', choices=('soniox', 'fake'), default='soniox')
    run.add_argument('--key-file', help='env-style file with SONIOX_API_KEY (mode 0600); required for soniox')
    run.add_argument('--budget-usd', type=float, required=True, help='hard spend cap for this output directory')
    sc = top_sub.add_parser(
        'score',
        parents=[common],
        help='score timed transcripts against other recorders of the same conversation (private outputs)',
    )
    sc.add_argument('--references', required=True, help='CSV with time, device and text columns (one row per line)')
    sc.add_argument('--time-column', default='time', help='CSV time column (ISO; naive values use --naive-utc-offset)')
    sc.add_argument('--naive-utc-offset', type=float, default=0.0, help='hours east of UTC for naive reference times')
    sc.add_argument('--reference-device', action='append', required=True, help='device name to use as a reference')
    sc.add_argument(
        '--system', action='append', required=True, help='NAME=FILE.jsonl, lines [epoch seconds, text]; repeatable'
    )
    sc.add_argument('--anchor', help='system whose clock the references are aligned to (default: the first)')
    sc.add_argument('--start', required=True, help='ISO instant, inclusive')
    sc.add_argument('--end', required=True, help='ISO instant, exclusive')
    sc.add_argument(
        '--coverage', help='JSON list of [start epoch, end epoch] audio intervals; adds a covered-minutes view'
    )
    sc.add_argument('--out', required=True, help='private output directory (created 0700, outside git)')


def _instant(value: Optional[str], what: str) -> Optional[datetime]:
    if value is None:
        return None
    parsed = inputs.parse_instant(value)
    if parsed is None:
        raise ValueError(f'{what} is not an ISO-8601 instant')
    return parsed


def _engine(args: argparse.Namespace) -> Any:
    if args.engine == 'fake':
        return engines.FakeEngine()
    if not args.key_file:
        raise ValueError('--engine soniox needs --key-file')
    return engines.SonioxEngine(inputs.read_key_file(Path(args.key_file)))


def _text_summary(summary: dict[str, Any]) -> str:
    cov, res, bef, aft = summary['coverage'], summary['engine_results'], summary['before'], summary['after']
    return '\n'.join(
        [
            f"selected {cov['selected']} · with audio {cov['with_audio']} · missing {cov['missing_audio']} "
            f"· invalid {cov['invalid_audio']} · over cap {cov['too_long_skipped']} "
            f"· audio hours {cov['audio_hours_with_audio']}",
            f"engine calls {res['calls']} · cache hits {res['cache_hits']} · done {res['done']} "
            f"· errors {sum(res['errors_by_kind'].values())} · not run budget {res['not_run_budget']} "
            f"· not run transport {res['not_run_transport']}",
            f"compared {summary['compared']} · CJK {bef['cjk_chars']} -> {aft['cjk_chars']} "
            f"· Latin words {bef['latin_words']} -> {aft['latin_words']} "
            f"· code-switched {bef['recordings_code_switched']} -> {aft['recordings_code_switched']}",
            f"spent ${summary['spend']['settled_usd']:.4f} of ${summary['budget_usd']:.2f} "
            f"· stopped: {summary['stopped'] or 'no'} · exit {summary['exit_code']}",
        ]
    )


def _reference_rows(path: Path, column: str, offset_hours: float) -> dict[str, list[tuple[float, str]]]:
    zone = timezone(timedelta(hours=offset_hours))
    out: dict[str, list[tuple[float, str]]] = {}
    with open(path, encoding='utf-8', newline='') as handle:
        for row in csv.DictReader(handle):
            moment = datetime.fromisoformat(row[column].strip().replace('Z', '+00:00'))
            moment = moment if moment.tzinfo else moment.replace(tzinfo=zone)
            out.setdefault(row['device'], []).append((moment.timestamp(), row['text']))
    return out


def _timed(path: Path) -> list[tuple[float, str]]:
    rows = []
    for line in Path(path).read_text(encoding='utf-8').splitlines():
        if line.strip():
            t, text = json.loads(line)
            rows.append((float(t), str(text)))
    return sorted(rows)


def score(args: argparse.Namespace, as_json: bool) -> int:
    try:
        start, end = _instant(args.start, '--start'), _instant(args.end, '--end')
        if not start or not end or end <= start:
            raise ValueError('--start and --end must be instants with start < end')
        window = reference_score.Window(start.timestamp(), end.timestamp())
        rows = _reference_rows(Path(args.references), args.time_column, args.naive_utc_offset)
        missing = [d for d in args.reference_device if d not in rows]
        if missing or len(args.reference_device) < 2:
            raise ValueError('need at least two reference devices present in --references')
        systems = {}
        for spec in args.system:
            name, sep, path = spec.partition('=')
            if not sep or not name or name in systems:
                raise ValueError('--system takes a unique NAME=FILE.jsonl')
            systems[name] = _timed(Path(path))
        anchor = args.anchor or next(iter(systems))
        if anchor not in systems:
            raise ValueError('--anchor must name a --system')
        refs = reference_score.align({d: rows[d] for d in args.reference_device}, systems[anchor], window)
        out = private_dir(Path(args.out).expanduser(), 'score out')
        result = {
            'window': [args.start, args.end],
            'anchor': anchor,
            'columns': reference_score.leave_one_out({**systems, **refs}, refs, window),
            'window_minutes': int((window.end - window.start) // 60),
            'wrong_script_chars': {name: reference_score.wrong_script_chars(items) for name, items in systems.items()},
        }
        if args.coverage:
            minutes = reference_score.covered_minutes(json.loads(Path(args.coverage).read_text()), window)
            result['covered_minutes'] = len(minutes)
            result['covered_columns'] = reference_score.leave_one_out({**systems, **refs}, refs, window, minutes)
        atomic_write_json(out / 'scores.json', result)
    except (ValueError, KeyError, FileNotFoundError, StoreRefused) as error:
        message = str(error)
        print(
            json.dumps({'error': message}) if as_json else f'error: {message}',
            file=sys.stdout if as_json else sys.stderr,
        )
        return preview.EXIT_ERROR
    if as_json:
        print(json.dumps(result, indent=2))
    else:
        views = [('all minutes', result['columns'])]
        if 'covered_columns' in result:
            views.append((f"{result['covered_minutes']} covered minutes", result['covered_columns']))
        for label, view in views:
            print(f'== {label} (consensus recall / precision / F1)')
            for name, columns in view.items():
                cells = '  '.join(
                    f"{k} {v['consensus_recall']:.3f}/{v['precision']:.3f}/{v['f1']:.3f}" for k, v in columns.items()
                )
                print(f'{name}: {cells}')
    return 0


def run(args: argparse.Namespace, as_json: bool) -> int:
    if args.retranscribe_command == 'score':
        return score(args, as_json)
    try:
        config = preview.Config(
            snapshot=Path(args.snapshot).expanduser(),
            audio_dir=Path(args.audio_dir).expanduser(),
            out=Path(args.out).expanduser(),
            engine=_engine(args),
            budget_usd=float(args.budget_usd),
            start=_instant(args.start, '--start'),
            end=_instant(args.end, '--end'),
            limit=args.limit,
        )
        if config.budget_usd < 0:
            raise ValueError('--budget-usd must be >= 0')
        if args.limit is not None and args.limit < 1:
            raise ValueError('--limit must be >= 1')
        result = preview.run_preview(config)
    except (ValueError, FileNotFoundError, StoreRefused) as error:
        message = str(error)
        if as_json:
            print(json.dumps({'error': message, 'kind': type(error).__name__}))
        else:
            print(f'error: {message}', file=sys.stderr)
        return preview.EXIT_ERROR
    if as_json:
        print(json.dumps(result.summary, ensure_ascii=False, indent=2, default=str))
    else:
        print(_text_summary(result.summary))
    return result.exit_code
