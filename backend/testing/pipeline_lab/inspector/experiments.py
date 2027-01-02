"""Hill-climb experiment scorecards for the inspector: ``<root>/experiments/<name>.json`` and the numbers
``experiment compare --json`` prints, computed by the same :func:`experiment.compare` (one scoring
implementation, never a second one here).

A manifest records the accepted run of each ``day/arm`` and nothing about how to compare them: no baseline, no
noise arm, no ``--root-for`` and no ``--ground-truth``. So the caller picks the baseline and the noise arm (the
first arm of the manifest is the default baseline; there is no default noise arm), every arm resolves its runs in
this store only, and what cannot be scored is listed in ``gaps`` instead of guessed. ``arms`` and ``days`` in a
manifest hold only its last ``experiment run``; ``runs`` keeps every accepted ``day/arm``, so both come from there.

Read-only. Every experiment name, arm, day and run id that becomes a path passes the reader's id check and must
resolve inside the store. Output is numbers, arm labels, days and run ids only.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional

from testing.pipeline_lab import experiment
from testing.pipeline_lab.inspector.reader import ID_PATTERN, NotFound, Reader, inside, safe_id

# Files a run's scorecard numbers are read from (``quality_metrics.day_metrics`` / ``experiment_metrics``).
SCORED_FILES = (
    'conversations',
    'llm_calls.jsonl',
    'day.json',
    'v3_recordings.json',
    'quality_inputs.json',
    'quality.json',
    'firestore_ops.json',
    'run.json',
)
GROUND_TRUTH_GAP = 'hidden_real_min needs compare --ground-truth, which the manifest does not record'
CACHE_LIMIT = 64


def _sig(path: Path) -> Optional[tuple[int, int]]:
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    return info.st_mtime_ns, info.st_size


def _ordered(values: Iterable[Any]) -> list[str]:
    return list(dict.fromkeys(v for v in values if isinstance(v, str) and v))


def _label(value: str, what: str) -> str:
    """An arm label as ``compare`` names it (``slug``), refused unless it is also a valid id."""
    try:
        return safe_id(experiment.slug(value), what)
    except experiment.ExperimentError:
        raise NotFound(f'invalid {what}') from None


def _labels(values: Iterable[str], what: str) -> list[str]:
    """Valid arm labels or days from a manifest; anything else is skipped, never turned into a path."""
    out = []
    for value in values:
        try:
            out.append(_label(value, what) if what == 'arm' else safe_id(value, what))
        except NotFound:
            continue
    return _ordered(out)


def names(reader: Reader) -> list[str]:
    folder = inside(reader.root, 'experiments')
    if not folder.is_dir():
        return []
    out = []
    for path in sorted(folder.glob('*.json')):
        stem = path.stem
        # ``compare --name`` reads ``experiments/<slug(name)>.json``: other stems could not be compared.
        if ID_PATTERN.fullmatch(stem) and '..' not in stem and experiment.slug(stem) == stem:
            out.append(stem)
    return out


def manifest(reader: Reader, name: str) -> dict[str, Any]:
    data = reader._json('experiments', safe_id(name, 'experiment') + '.json')
    if not isinstance(data, dict):
        raise NotFound('experiment not found')
    return data


def manifest_arms(data: Mapping[str, Any]) -> list[str]:
    keys = [key.partition('/')[2] for key in (data.get('runs') or {}) if isinstance(key, str)]
    return _ordered([*(data.get('arms') or []), *keys])  # the last run's plan order first


def manifest_days(data: Mapping[str, Any]) -> list[str]:
    keys = [key.partition('/')[0] for key in (data.get('runs') or {}) if isinstance(key, str)]
    return _ordered([*(data.get('days') or []), *keys])


def experiments_list(reader: Reader) -> list[dict[str, Any]]:
    rows = []
    for name in names(reader):
        try:
            data = manifest(reader, name)
        except (NotFound, ValueError):
            continue
        runs = [entry for entry in (data.get('runs') or {}).values() if isinstance(entry, Mapping)]
        stamp = _sig(inside(reader.root, 'experiments', name + '.json'))
        rows.append(
            {
                'name': name,
                'status': data.get('status'),
                'measurement_validity': data.get('measurement_validity'),
                'arms': manifest_arms(data),
                'days': manifest_days(data),
                'runs': len(runs),
                'runs_ok': sum(entry.get('status') == 'ok' for entry in runs),
                'updated_at': (
                    datetime.fromtimestamp(stamp[0] / 1e9, timezone.utc).isoformat().replace('+00:00', 'Z')
                    if stamp
                    else None
                ),
            }
        )
    rows.sort(key=lambda row: (row['updated_at'] or '', row['name']), reverse=True)
    return rows


def _resolve(reader: Reader, data: Mapping[str, Any], day: str, arm: str) -> tuple[Optional[str], Optional[str]]:
    """``(run_id, None)`` when ``compare`` would score a run for this day and arm in this store, else
    ``(None, why)``. The run directory comes from ``experiment._run_dir``, the path ``compare`` reads."""
    entry = ((data.get('runs') or {}).get(f'{day}/{arm}')) or {}
    if isinstance(entry, Mapping) and entry.get('status') not in (None, 'ok'):
        return None, f'run {entry.get("status")}'
    try:
        run_dir = experiment._run_dir(reader.root, data, day, arm)
    except experiment.ExperimentError as error:
        return None, str(error)
    run_id = run_dir.name
    if run_dir.parent != reader.root / 'runs' or not ID_PATTERN.fullmatch(run_id) or '..' in run_id:
        return None, 'invalid run id'
    try:
        if not (inside(reader.root, 'runs', run_id, 'conversations')).is_dir():
            return None, 'no run in this store'
        inside(reader.root, 'runs', run_id, 'run.json')
        if not experiment._complete(run_dir, day):
            return None, 'incomplete run'
    except NotFound:
        return None, 'run outside the store'
    except (OSError, ValueError):
        return None, 'unreadable run'
    return run_id, None


def _stamp(reader: Reader, name: str, run_ids: Iterable[str]) -> tuple:
    parts: list[Any] = [_sig(inside(reader.root, 'experiments', name + '.json'))]
    for run_id in sorted(set(run_ids)):
        base = reader.root / 'runs' / run_id
        parts.append((run_id, tuple(_sig(base / file) for file in SCORED_FILES)))
    return tuple(parts)


def experiment_view(
    reader: Reader,
    name: str,
    *,
    baseline: Optional[str] = None,
    noise_arm: Optional[str] = None,
    arms: Optional[Iterable[str]] = None,
) -> dict[str, Any]:
    """The manifest's arms and days, which runs exist for each, and the ``compare`` scorecard over what can be
    scored. ``card`` is exactly what ``experiment compare --json`` prints for the same selection."""
    name = safe_id(name, 'experiment')
    if name not in names(reader):
        raise NotFound('experiment not found')
    data = manifest(reader, name)
    own_arms = _labels(manifest_arms(data), 'arm')
    own_days = _labels(manifest_days(data), 'day')
    known = list(own_arms)
    for other in names(reader):
        if other != name:
            try:
                known += _labels(manifest_arms(manifest(reader, other)), 'arm')
            except (NotFound, ValueError):
                continue
    known = _ordered(known)

    base = _label(baseline, 'baseline') if baseline else (own_arms[0] if own_arms else None)
    noise = _label(noise_arm, 'noise arm') if noise_arm else None
    requested = [_label(arm, 'arm') for arm in arms] if arms is not None else own_arms
    chosen = [arm for arm in requested if arm not in (base, noise)]
    known = _ordered([*known, *filter(None, [base, noise]), *chosen])

    coverage: dict[str, dict[str, Optional[str]]] = {}
    reasons: dict[str, dict[str, str]] = {}
    for arm in known:
        for day in own_days:
            run_id, why = _resolve(reader, data, day, arm)
            coverage.setdefault(arm, {})[day] = run_id
            if why:
                reasons.setdefault(arm, {})[day] = why

    gaps: list[str] = []
    selection = {'baseline': base, 'noise_arm': noise, 'arms': chosen, 'days': []}
    out: dict[str, Any] = {
        'name': name,
        'status': data.get('status'),
        'arms': own_arms,
        'days': own_days,
        'known_arms': known,
        'coverage': coverage,
        'selection': selection,
        'gaps': gaps,
        'measurement_validity': 'invalid-test',
        'card': None,
        'error': None,
    }
    if len(requested) != len(set(requested)):
        out['error'] = 'duplicate arm after normalization'
        return out
    if noise and noise == base:
        out['error'] = 'noise arm must differ from baseline'
        return out
    if base is None or not own_days:
        out['error'] = 'the manifest has no runs'
        return out

    def missing(arm: str, days: Iterable[str]) -> str:
        why = reasons.get(arm, {})
        return ', '.join(f'{day} ({why.get(day, "no run")})' for day in days)

    days = [day for day in own_days if coverage[base].get(day)]
    if len(days) < len(own_days):
        gone = [day for day in own_days if day not in days]
        gaps.append(f'baseline {base}: no scorable run for {missing(base, gone)}; those days are left out')
    for arm in chosen:
        lacking = [day for day in days if not coverage[arm].get(day)]
        if lacking:
            gaps.append(f'arm {arm}: no scorable run for {missing(arm, lacking)}; those days are left out')
            days = [day for day in days if day not in lacking]
    if noise is not None:
        lacking = [day for day in days if not coverage[noise].get(day)]
        if lacking:
            gaps.append(
                f'noise arm {noise}: no scorable run in this store for {missing(noise, lacking)}; no noise band '
                '(compare --root-for is not recorded in the manifest)'
            )
            noise = None
            selection['noise_arm'] = None
    else:
        gaps.append('no noise arm picked: deltas have no noise band')
    gaps.append(GROUND_TRUTH_GAP)
    selection['days'] = days
    if not days:
        out['error'] = 'no day has a scorable run for every picked arm'
        return out

    key = (name, base, noise, tuple(chosen), tuple(days))
    stamp = _stamp(
        reader, name, (coverage[arm][day] for arm in [base, *filter(None, [noise]), *chosen] for day in days)
    )
    cache = reader.experiment_cache
    hit = cache.get(key)
    if hit is None or hit[0] != stamp:
        try:
            result: Any = experiment.compare(
                root=reader.root, arms=chosen, days=days, baseline=base, noise_arm=noise, name=name
            )
        except (experiment.ExperimentError, OSError, ValueError) as error:
            # As the CLI does: compare's own messages carry arm labels, days and run ids only; others, the type.
            result = {'error': str(error) if isinstance(error, experiment.ExperimentError) else type(error).__name__}
        if len(cache) >= CACHE_LIMIT:
            cache.clear()
        hit = (stamp, result)
        cache[key] = hit
    if 'error' in hit[1]:
        out['error'] = hit[1]['error']
    else:
        # Optional metrics are gaps by design. Dropping a requested day or noise arm invalidates this selection.
        if days == own_days and (noise_arm is None or noise is not None):
            out['measurement_validity'] = 'valid'
        out['card'] = {**hit[1], 'measurement_validity': out['measurement_validity']}
    return out
