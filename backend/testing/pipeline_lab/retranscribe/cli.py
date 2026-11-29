"""``python -m testing.pipeline_lab retranscribe preview`` (registered in ``testing/pipeline_lab/cli.py``).

Exit codes follow the lab: 0 done (engine errors are counted, not fatal), 2 refusal or error, 3 transport
stop (five engine failures in a row), 4 spend stop (the budget refused the next reservation).
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from testing.pipeline_lab.retranscribe import engines, inputs, preview
from testing.pipeline_lab.store import StoreRefused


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


def run(args: argparse.Namespace, as_json: bool) -> int:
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
