"""Plain-text report of a push-wakes whole-chain run: the arm table, read counts and the scenarios."""

from testing.batch_push_chain import collect as rows
from testing.batch_push_chain.plans import CLASSES, Timing

SPANS = (
    ('ready>commit', 'ready_at', 'committed_at'),
    ('commit>written', 'committed_at', 'written_at'),
    ('written>closed', 'written_at', 'closed_at'),
    ('ready>written', 'ready_at', 'written_at'),
    ('admitted>closed', 'admitted_at', 'closed_at'),
)


def cell(units: list[dict], kind: str | None, admitted: bool, *, followers: bool = False) -> list[dict]:
    """Units of one class and group. ``followers`` leaves out the scripted heads (the failed or held unit)."""
    return [
        unit
        for unit in units
        if (kind is None or unit['kind'] == kind)
        and unit['cohort'] == admitted
        and not (followers and unit['role'] == 'head')
    ]


def median(units: list[dict], start: str, end: str) -> float | None:
    made = rows.summary(rows.spans(units, start, end))
    return None if made is None else made['median']


def largest(units: list[dict], start: str, end: str) -> float | None:
    made = rows.summary(rows.spans(units, start, end))
    return None if made is None else made['max']


def _triple(units: list[dict], start: str, end: str) -> str:
    made = rows.summary(rows.spans(units, start, end))
    return '-' if made is None else f"{made['median']:.1f}/{made['p90']:.1f}/{made['max']:.1f}"


def arm_table(arms: dict) -> list[str]:
    lines = [
        'Seconds, median/90th/max. "on" accounts are the cohort (rule commit_wake on in the accounts and new '
        'arms); "off" accounts never have it. Rule batch_scan_pace (both scans, every account) is on in the '
        'new arm only.',
        f"{'class':7}{'group':6}{'arm':10}{'n':>4}  "
        + '  '.join(f'{name:>17}' for name, _, _ in SPANS)
        + '  commit flags',
    ]
    for kind in (*CLASSES, None):
        for admitted in (True, False):
            for name in arms:
                units = cell(arms[name]['rows']['units'], kind, admitted)
                flags: dict[str, int] = {}
                for unit in units:
                    for flag in unit.get('flags') or []:
                        flags[flag] = flags.get(flag, 0) + 1
                lines.append(
                    f"{kind or 'all':7}{'on' if admitted else 'off':6}{name:10}{len(units):>4}  "
                    + '  '.join(f'{_triple(units, start, end):>17}' for _, start, end in SPANS)
                    + '  '
                    + ', '.join(f'{flag} {count}' for flag, count in sorted(flags.items()))
                )
    return lines


def reads_table(arms: dict) -> list[str]:
    lines = ['Firestore reads billed to the two writing instances of each arm, over the same window:']
    origins = sorted({origin for arm in arms.values() for origin in arm['reads']})
    units = len(arms['baseline']['rows']['units'])
    lines.append(f"{'origin':72}" + ''.join(f'{name:>10}' for name in arms))
    for origin in origins:
        lines.append(f'{origin:72}' + ''.join(f"{arm['reads'].get(origin, 0):>10.0f}" for arm in arms.values()))
    totals = {name: sum(arms[name]['reads'].values()) for name in arms}
    lines.append(f"{'all':72}" + ''.join(f'{totals[name]:>10.0f}' for name in arms))
    per_unit = ', '.join(
        f'{name} {totals[name] / units:.1f}'
        + ('' if name == 'baseline' else f" ({(totals[name] / totals['baseline'] - 1) * 100:+.0f}%)")
        for name in arms
    )
    lines.append(f"per unit ({units} units, window {arms['new']['window_seconds']:.0f} s): {per_unit}")
    return lines


def paths(result: dict) -> dict[str, float]:
    """Rows written by this world's instances, by what started the walk and by cohort."""
    made: dict[str, float] = {}
    for snapshot in result['instances']:
        for name, labels, value in (snapshot or {}).get('samples', []):
            if name == 'omi_batch_pipeline_commit_to_text_seconds_count':
                key = f"{labels.get('path')}/{labels.get('cohort')}"
                made[key] = made.get(key, 0.0) + value
    return dict(sorted(made.items()))


def scenario_lines(name: str, result: dict) -> list[str]:
    if 'error' in result:
        return [f'{name}: did not run to the end', result['error']]
    units = result['rows']['units']
    origin = result.get('restarted') or result.get('killed') or result.get('started')
    lines = [
        f"{name}: {len(units)} units, progress {result.get('progress')}, written by {paths(result)}",
        f"  commit>written {_triple(units, 'committed_at', 'written_at')}  "
        f"written>closed {_triple(units, 'written_at', 'closed_at')}  (median/90th/max)",
    ]
    for label in ('killed', 'restarted'):
        if label in result:
            written = [unit['written_at'] - result[label] for unit in units if unit.get('written_at')]
            closed = [unit['closed_at'] - result[label] for unit in units if unit.get('closed_at')]
            # A run that timed out may have written or closed nothing: say so, do not fail the report.
            last = lambda spans: f'{max(spans):.1f} s later' if spans else 'never'
            lines.append(f'  after "{label}": last unit written {last(written)}, last upload closed {last(closed)}')
    if 'pace_seconds' in result:
        # Scenario 7: the accounts whose failed closing attempt was retried in process, against the rest.
        lines.append(
            f"  scan pace {result['pace_seconds']:.0f} s (rule payload); written>closed, "
            f"commit_wake accounts {_triple(cell(units, None, True), 'written_at', 'closed_at')}, "
            f"other accounts {_triple(cell(units, None, False), 'written_at', 'closed_at')}"
        )
    if origin is None:
        lines.append('  (no origin)')
    return lines


def render(results: dict, timing: Timing, wall: float) -> str:
    lines = [f'push-wakes whole chain, timings: {timing.name}, wall {wall:.0f} s', f'{timing}', '']
    arms = results.get('arms')
    if isinstance(arms, dict) and 'error' not in arms:
        lines += arm_table(arms) + [''] + reads_table(arms) + ['']
        for name in arms:
            lines.append(f'{name}: rows written by {paths(arms[name])}')
        seconds = {**arms['new']['phases'], **arms['new']['finish_seconds']}
        lines.append('arms, seconds: ' + ', '.join(f'{label} {value:.0f}' for label, value in seconds.items()))
        lines.append('')
    elif arms:
        lines += ['arms: did not run to the end', arms['error'], '']
    for name, result in results.items():
        if name != 'arms':
            lines += scenario_lines(name, result)
    return '\n'.join(lines)
