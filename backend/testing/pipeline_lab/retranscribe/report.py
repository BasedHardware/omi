"""Outputs of the re-transcription preview.

``OUT/recordings/<id>.json`` (private: text and ids), ``OUT/report.md`` (private: text and ids, 0600) and
``OUT/summary.json`` (counts only, no text and no ids: safe to share). Writers are atomic, files are 0600.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path
from typing import Any

from testing.pipeline_lab.retranscribe import textstats
from testing.pipeline_lab.store import atomic_write_json, private_write_text, safe_segment

TOP_CHANGES = 25


def record_json(row: Any) -> dict[str, Any]:
    return {
        'recording_id': row.rid,
        'recorded_start': row.recorded_start,
        'before': row.before,
        'audio': {'coverage': row.coverage, 'seconds': row.seconds, 'index_status': row.index_status},
        'engine': {'state': row.state, 'error_kind': row.error_kind, 'cache_hit': row.cache_hit},
        'after': row.after,
    }


def write_recording(rec_dir: Path, row: Any) -> None:
    atomic_write_json(Path(rec_dir) / f'{safe_segment(row.rid, "recording id")}.json', record_json(row))


def _totals(profiles: list[dict[str, Any]]) -> dict[str, int]:
    return {
        'cjk_chars': sum(p['cjk_chars'] for p in profiles),
        'latin_words': sum(p['latin_words'] for p in profiles),
        'recordings_with_cjk': sum(1 for p in profiles if p['cjk_chars'] > 0),
        'recordings_with_latin': sum(1 for p in profiles if p['latin_words'] > 0),
        'recordings_code_switched': sum(1 for p in profiles if textstats.is_code_switched(p)),
    }


def _group(rows: list[Any]) -> dict[str, dict[str, Any]]:
    groups: dict[str, dict[str, Any]] = {}
    for row in rows:
        name = str(row.before['dominant_provider'])
        group = groups.setdefault(name, {'selected': 0, 'compared': 0, 'before': [], 'after': [], 'zero_to_cjk': 0})
        group['selected'] += 1
        if row.state == 'done' and row.after is not None:
            group['compared'] += 1
            group['before'].append(row.before)
            group['after'].append(row.after)
            if row.before['cjk_chars'] == 0 and row.after['cjk_chars'] > 0:
                group['zero_to_cjk'] += 1
    return {
        name: {
            'selected': g['selected'],
            'compared': g['compared'],
            'before_cjk_chars': sum(p['cjk_chars'] for p in g['before']),
            'after_cjk_chars': sum(p['cjk_chars'] for p in g['after']),
            'before_latin_words': sum(p['latin_words'] for p in g['before']),
            'after_latin_words': sum(p['latin_words'] for p in g['after']),
            'zero_to_cjk': g['zero_to_cjk'],
            'code_switched_after': sum(1 for p in g['after'] if textstats.is_code_switched(p)),
        }
        for name, g in sorted(groups.items())
    }


def build_summary(rows: list[Any], meta: dict[str, Any]) -> dict[str, Any]:
    compared = [r for r in rows if r.state == 'done' and r.after is not None]
    before = _totals([r.before for r in compared])
    after = _totals([r.after for r in compared])
    ready = [r for r in rows if r.coverage == 'ready']
    states = Counter(r.state for r in rows)
    calls = sum(1 for r in rows if r.state == 'done' and not r.cache_hit) + states['error']
    return {
        'engine': meta['engine'],
        'model': meta['model'],
        'window': meta['window'],
        'limit': meta['limit'],
        'selection': meta['selection'],
        'coverage': {
            'selected': len(rows),
            'with_audio': len(ready),
            'missing_audio': sum(1 for r in rows if r.coverage == 'missing'),
            'invalid_audio': sum(1 for r in rows if r.coverage == 'invalid'),
            'too_long_skipped': sum(1 for r in rows if r.coverage == 'too_long'),
            'audio_hours_with_audio': round(sum(r.seconds for r in ready) / 3600.0, 3),
            'audio_hours_compared': round(sum(r.seconds for r in compared) / 3600.0, 3),
            'index_status': dict(sorted(Counter(r.index_status or 'none' for r in rows).items())),
        },
        'engine_results': {
            'calls': calls,
            'cache_hits': sum(1 for r in rows if r.cache_hit),
            'done': states['done'],
            'errors_by_kind': dict(
                sorted(Counter(r.error_kind or 'error' for r in rows if r.state == 'error').items())
            ),
            'not_run_budget': states['not_run_budget'],
            'not_run_transport': states['not_run_transport'],
        },
        'compared': len(compared),
        'before': before,
        'after': after,
        'recordings_zero_to_cjk': sum(1 for r in compared if r.before['cjk_chars'] == 0 and r.after['cjk_chars'] > 0),
        'languages_after': dict(sorted(Counter(str(r.after['language']) for r in compared).items())),
        'by_production_provider': _group(rows),
        'budget_usd': meta['budget_usd'],
        'rate_usd_per_hour': meta['rate_usd_per_hour'],
        'spend': meta['spend'],
        'stopped': meta['stopped'],
        'exit_code': meta['exit_code'],
    }


def _fence(text: str) -> str:
    longest = max((len(run) for run in re.findall(r'~+', text)), default=0)
    return '~' * max(3, longest + 1)


def _block(text: str) -> list[str]:
    body = text or '(empty)'
    fence = _fence(body)
    return [fence + 'text', body, fence]


def _money(value: float) -> str:
    return f'${value:.4f}'


def _report_md(rows: list[Any], summary: dict[str, Any]) -> str:
    cov, res, bef, aft = summary['coverage'], summary['engine_results'], summary['before'], summary['after']
    spend, window = summary['spend'], summary['window']
    lines = [
        '# Re-transcription preview (private)',
        '',
        'Holds transcript text and recording ids. Do not share this file; share `summary.json`.',
        '',
        f"Window: {window['start'] or 'open'} to {window['end'] or 'open'} · engine {summary['engine']} "
        f"({summary['model']}) · budget {_money(summary['budget_usd'])} · spent {_money(spend['settled_usd'])} "
        f"· committed {_money(spend['committed_usd'])} · stopped: {summary['stopped'] or 'no'}",
        '',
        '## Coverage',
        '',
        '| | recordings |',
        '|---|---:|',
        f"| selected | {cov['selected']} |",
        f"| with audio | {cov['with_audio']} |",
        f"| missing audio | {cov['missing_audio']} |",
        f"| invalid audio | {cov['invalid_audio']} |",
        f"| over the duration cap (skipped) | {cov['too_long_skipped']} |",
        f"| audio hours with audio | {cov['audio_hours_with_audio']} |",
        '',
        'Index status of selected recordings: ' + ', '.join(f'{k} {v}' for k, v in cov['index_status'].items()) + '.',
        '',
        '## Engine results',
        '',
        f"calls {res['calls']} · cache hits {res['cache_hits']} · done {res['done']} · errors "
        + (', '.join(f'{k} {v}' for k, v in res['errors_by_kind'].items()) or 'none')
        + f" · not run (budget) {res['not_run_budget']} · not run (transport) {res['not_run_transport']}",
        '',
        f"## Totals on the {summary['compared']} recordings with an engine transcript",
        '',
        '| | production | engine |',
        '|---|---:|---:|',
        f"| CJK characters | {bef['cjk_chars']} | {aft['cjk_chars']} |",
        f"| Latin words | {bef['latin_words']} | {aft['latin_words']} |",
        f"| recordings with CJK | {bef['recordings_with_cjk']} | {aft['recordings_with_cjk']} |",
        f"| recordings with Latin words | {bef['recordings_with_latin']} | {aft['recordings_with_latin']} |",
        f"| recordings with both scripts (code-switched) | {bef['recordings_code_switched']} "
        f"| {aft['recordings_code_switched']} |",
        f"| recordings going from 0 CJK to more than 0 | | {summary['recordings_zero_to_cjk']} |",
        '',
        'Languages the engine reported: '
        + (', '.join(f'{k} {v}' for k, v in summary['languages_after'].items()) or 'none')
        + '.',
        '',
        '## By production stt_provider (dominant provider per recording)',
        '',
        '| provider | selected | compared | CJK before | CJK after | Latin before | Latin after '
        '| 0 to CJK | code-switched after |',
        '|---|---:|---:|---:|---:|---:|---:|---:|---:|',
    ]
    for name, g in summary['by_production_provider'].items():
        lines.append(
            f"| {name} | {g['selected']} | {g['compared']} | {g['before_cjk_chars']} | {g['after_cjk_chars']} "
            f"| {g['before_latin_words']} | {g['after_latin_words']} | {g['zero_to_cjk']} "
            f"| {g['code_switched_after']} |"
        )
    lines += ['', f'## Largest CJK changes (top {TOP_CHANGES})', '']
    compared = [r for r in rows if r.state == 'done' and r.after is not None]
    compared.sort(key=lambda r: (-(r.after['cjk_chars'] - r.before['cjk_chars']), r.recorded_start, r.rid))
    for number, row in enumerate(compared[:TOP_CHANGES], start=1):
        delta = row.after['cjk_chars'] - row.before['cjk_chars']
        lines += [
            f'### {number}. recording `{row.rid}` · {row.recorded_start} · production {row.before["dominant_provider"]}'
            f' · CJK {row.before["cjk_chars"]} to {row.after["cjk_chars"]} (+{delta})',
            '',
            'Production:',
            *_block(row.before['text']),
            '',
            f'Engine ({row.after["language"]}):',
            *_block(row.after['text']),
            '',
        ]
    return '\n'.join(lines) + '\n'


def write_outputs(out: Path, rows: list[Any], summary: dict[str, Any]) -> None:
    out = Path(out)
    private_write_text(out / 'report.md', _report_md(rows, summary))
    atomic_write_json(out / 'summary.json', summary)
