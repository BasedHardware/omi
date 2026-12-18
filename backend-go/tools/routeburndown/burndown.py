"""apid route burn-down: one row per Python route, with its traffic and its single Go status.

Joins four inputs and prints a Markdown table plus totals by status:

  python3 burndown.py PYTHON.json APID_ALL.json APID_RO.json WAVES.json TRAFFIC.csv

- PYTHON.json: `[{"method", "path"}]` in Starlette match order (`python_routes.py`).
- APID_ALL.json, APID_RO.json: `go run ./cmd/apid --dump-routes --mode=all` and `--mode=read-only`.
- WAVES.json: `backend-go/deploy/apid/waves.json` (2A to 2C). Until Lane A merges it, read it from its branch:
  `git show origin/lane/apid-rolling-waves:backend-go/deploy/apid/waves.json > waves.json`.
- TRAFFIC.csv: `service,method,template,requests,request_seconds,...`, one aggregate row per
  Python route (`traffic_query.py`; matched routes at any volume). Route templates and counts only;
  keep it out of Git.

Statuses, first match wins:
1. `decided.json` (beside this file): decided waves, parity gaps, slices, never-route paths, whole units.
2. A waves.json route: `in wave 2A|2B|2C`.
3. apid mounts it read-only: a non-GET is `in wave 2D`; a GET is `ported, wave-ready`, or
   `ported, not wired` when it needs the production activity hook apid does not have yet.
4. apid has it only in full mode (a write): `ported, not at parity`, as no write has replay parity.
5. A route declared in a Go package under `internal/api` that no binary imports: `ported, not wired`.
   Inferred from source: a method declared with its path must match; a path built in a loop counts
   with any method the package names, noted `method inferred`.
6. Otherwise `not ported`. Traffic that matches no Python route is listed as `(no Python route)`; the
   query's `(unmatched classes under 50)` remainder is listed as unattributed.
"""

from __future__ import annotations

import csv
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
GO_ROOT = HERE.parents[1]
STATUSES = (
    'serving',
    'in wave',
    'ported, wave-ready',
    'ported, not wired',
    'ported, not at parity',
    'not ported',
    'never',
)


def norm(path: str) -> str:
    return re.sub(r'\{[^}]*\}', '{}', path)


def template_regex(path: str) -> re.Pattern:
    """A Starlette template as a regex: `{name}` is one segment, `{name:path}` the rest."""
    parts = re.split(r'(\{[^}]*\})', path)
    return re.compile(
        '^'
        + ''.join(('.+' if p.endswith(':path}') else '[^/]+') if p.startswith('{') else re.escape(p) for p in parts)
        + '$'
    )


# A Go string expression: literals and identifiers joined by `+` (`local + "/receipts/wait"`).
_EXPR = r'(?:"[^"\n]*"|[A-Za-z_]\w*)(?:\s*\+\s*(?:"[^"\n]*"|[A-Za-z_]\w*))*'
_CONST = re.compile(r'^\s*(?:const\s+|var\s+)?([A-Za-z_]\w*)\s*=\s*(' + _EXPR + r')\s*$', re.M)
# A method declared together with its path: `{"GET", path}`, `Method: "GET", Pattern: path`, `add("GET", path`.
_PAIR = re.compile(r'"(GET|HEAD|POST|PUT|PATCH|DELETE)"\s*,\s*(?:Pattern:\s*)?(' + _EXPR + ')')


def _resolve(expr: str, consts: dict[str, str]) -> str | None:
    out = ''
    for part in re.split(r'\s*\+\s*', expr):
        if part.startswith('"'):
            out += part[1:-1]
        elif part in consts:
            out += consts[part]
        else:
            return None
    return out


def unwired_literals(go_root: Path) -> dict[str, tuple[set[str], set[str], dict[str, set[str]]]]:
    """(string literals, method literals, {path: methods declared with it}) per internal/api
    package that no cmd/ file imports.

    Pairs come from a method literal followed by a path expression whose constants resolve in the
    package. A route built in a loop or helper has no pair; its path then counts with any method
    the package names (`method inferred`), and a route built as `prefix + "tail"` is caught by
    joining two literals of the same package.
    """
    imported = set()
    for f in (go_root / 'cmd').rglob('*.go'):
        imported.update(re.findall(r'internal/api/([a-z0-9]+)"', f.read_text()))
    out = {}
    for pkg in sorted(p for p in (go_root / 'internal' / 'api').iterdir() if p.is_dir()):
        if pkg.name in imported:
            continue
        texts = [f.read_text() for f in pkg.glob('*.go') if not f.name.endswith('_test.go')]
        lits, methods, consts, pairs = set(), set(), {}, defaultdict(set)
        for text in texts:
            lits.update(re.findall(r'"([^"\s]+)"', text))
            methods.update(re.findall(r'"(GET|HEAD|POST|PUT|PATCH|DELETE)"', text))
        defs = [m for text in texts for m in _CONST.findall(text)]
        for _ in range(4):  # constants built from constants
            for name, expr in defs:
                if (value := _resolve(expr, consts)) is not None:
                    consts[name] = value
        for text in texts:
            for method, expr in _PAIR.findall(text):
                if (path := _resolve(expr, consts)) is not None and path.startswith('/'):
                    pairs[norm(path)].add(method)
        out[pkg.name] = ({norm(s) for s in lits}, methods, dict(pairs))
    return out


def unwired_unit(method: str, path: str, literals) -> tuple[str, bool] | None:
    """(package, paired) for the first unwired package that declares this route, else None.

    A path the package pairs with methods counts only for those methods.
    """
    want = norm(path)
    for unit, (lits, methods, pairs) in literals.items():
        if want in pairs:
            if method in pairs[want]:
                return unit, True
            continue
        if method in methods and (
            want in lits
            or any(lit.startswith('/') and want.startswith(lit) and want[len(lit) :] in lits for lit in lits)
        ):
            return unit, False
    return None


def classify(python, apid_all, apid_ro, waves, decided, literals):
    """{(method, path): (status, unit, note)} for every Python route."""
    full = {(r['method'], norm(r['path'])): r for r in apid_all}
    ro = {(r['method'], norm(r['path'])) for r in apid_ro if r['mountable_in_mode']}
    wave_of = {(r['method'], norm(r['pattern'])): (w['name'], r['unit']) for w in waves['waves'] for r in w['routes']}
    by_route = {(d['method'], norm(d['path'])): d for d in decided['routes'] if 'path' in d}
    by_unit = {d['unit']: d for d in decided['routes'] if 'path' not in d}
    out = {}
    for r in python:
        key = (r['method'], norm(r['path']))
        go = full.get(key)
        unit = go['unit'] if go else ''
        if key in by_route:
            d = by_route[key]
            out[key] = (d['status'], d.get('unit', unit), d.get('note', ''), d)
        elif r['path'] in decided['never_paths']:
            out[key] = ('never', unit, '', None)
        elif go and unit in by_unit:
            d = by_unit[unit]
            out[key] = (d['status'], unit, d.get('note', ''), None)
        elif key in wave_of:
            name, unit = wave_of[key]
            out[key] = (f'in wave {name}', unit, '', None)
        elif key in ro and r['method'] not in ('GET', 'HEAD'):
            out[key] = ('in wave 2D', unit, 'POST read', None)
        elif key in ro:
            out[key] = ('ported, wave-ready', unit, '', None)
        elif go and go['effect'] == 'mutation':
            out[key] = ('ported, not at parity', unit, 'writes: W1 rail, no replay parity', None)
        elif go and go['auth_activity'] == 'with_activity_hooks':
            out[key] = ('ported, not wired', unit, 'needs production activity hook', None)
        elif go:
            out[key] = ('ported, not at parity', unit, 'not mountable read-only', None)
        elif found := unwired_unit(r['method'], r['path'], literals):
            u, paired = found
            note = 'package not imported by apid' + ('' if paired else '; method inferred')
            out[key] = ('ported, not wired', u, note, None)
        else:
            out[key] = ('not ported', '', '', None)
    return out


def segments_match(template: str, observed: str) -> bool:
    """Second pass: the collapse also hides literal segments such as `conversations-v3`."""
    a, b = template.split('/'), observed.split('/')
    return len(a) == len(b) and all(x == y or x.startswith('{') or y in ('{id}', '{bp}') for x, y in zip(a, b))


def join(python, status, traffic):
    """Rows {service, method, path, requests, seconds, status, unit, note}, traffic matched in route order."""
    compiled = [(r['method'], r['path'], template_regex(r['path'])) for r in python]
    routes = {(r['method'], r['path']) for r in python}
    rows: dict[tuple, dict] = {}
    seen = set()
    for t in traffic:
        # traffic_query.py reads a matched class out under its Python template: take that route first.
        exact = (t['method'], t['template']) if (t['method'], t['template']) in routes else None
        match = (
            exact
            or next(((m, p) for m, p, rx in compiled if m == t['method'] and rx.match(t['template'])), None)
            or next(((m, p) for m, p, _ in compiled if m == t['method'] and segments_match(p, t['template'])), None)
        )
        if match is None:
            key = (t['service'], t['method'], t['template'])
            st, unit, note, d = (
                ('never', '', 'CORS preflight', None)
                if t['method'] == 'OPTIONS'
                else (
                    ('not ported', '', 'unattributed: unmatched classes under 50', None)
                    if t['template'].startswith('(')
                    else ('not ported', '', '(no Python route)', None)
                )
            )
        else:
            seen.add(match)
            key = (t['service'],) + match
            st, unit, note, d = status[(match[0], norm(match[1]))]
        for frac, s, n in (
            [(d['slice'], st, note), (1 - d['slice'], d['rest']['status'], d['rest']['note'])]
            if d and 'slice' in d
            else [(1.0, st, note)]
        ):
            row = rows.setdefault(
                key + (s,),
                {
                    'service': key[0],
                    'method': key[1],
                    'path': key[2],
                    'requests': 0.0,
                    'seconds': 0.0,
                    'status': s,
                    'unit': unit,
                    'note': n,
                },
            )
            row['requests'] += t['requests'] * frac
            row['seconds'] += t['request_seconds'] * frac
    for r in python:
        if (r['method'], r['path']) not in seen and r['method'] != 'HEAD':
            st, unit, note, _ = status[(r['method'], norm(r['path']))]
            rows[('-', r['method'], r['path'], st)] = {
                'service': '-',
                'method': r['method'],
                'path': r['path'],
                'requests': 0.0,
                'seconds': 0.0,
                'status': st,
                'unit': unit,
                'note': note,
            }
    return sorted(rows.values(), key=lambda r: (-r['requests'], r['path'], r['method']))


def bucket(status: str) -> str:
    return next(s for s in STATUSES if status.startswith(s))


def render(rows) -> str:
    total_r = sum(r['requests'] for r in rows) or 1
    total_s = sum(r['seconds'] for r in rows) or 1
    lines = [
        '| Service | Method | Template | Requests | Share | Req-s share | Go unit | Status | Note |',
        '| --- | --- | --- | ---: | ---: | ---: | --- | --- | --- |',
    ]
    for r in rows:
        lines.append(
            f"| {r['service']} | {r['method']} | `{r['path']}` | {r['requests']:,.0f} | {r['requests'] / total_r:.2%} | "
            f"{r['seconds'] / total_s:.2%} | {r['unit'] or '—'} | {r['status']} | {r['note']} |"
        )
    by = defaultdict(lambda: [0.0, 0.0, 0])
    for r in rows:
        b = by[r['status']]
        b[0] += r['requests']
        b[1] += r['seconds']
        b[2] += 1
    lines += [
        '',
        '| Status | Rows | Requests | Share | Request-seconds | Share |',
        '| --- | ---: | ---: | ---: | ---: | ---: |',
    ]
    for s in sorted(by, key=lambda s: (STATUSES.index(bucket(s)), s)):
        n, sec, c = by[s]
        lines.append(f'| {s} | {c} | {n:,.0f} | {n / total_r:.2%} | {sec:,.0f} | {sec / total_s:.2%} |')
    lines.append(f'| **total** | {len(rows)} | {total_r:,.0f} | 100% | {total_s:,.0f} | 100% |')
    return '\n'.join(lines)


def load_traffic(path: Path) -> list[dict]:
    with path.open() as f:
        return [
            {
                'service': r['service'],
                'method': r['method'],
                'template': r['template'],
                'requests': int(r['requests']),
                'request_seconds': float(r['request_seconds']),
            }
            for r in csv.DictReader(f)
        ]


def main(argv: list[str]) -> int:
    if len(argv) != 5:
        print(__doc__, file=sys.stderr)
        return 2
    python, apid_all, apid_ro, waves = (json.loads(Path(p).read_text()) for p in argv[:4])
    decided = json.loads((HERE / 'decided.json').read_text())
    status = classify(python, apid_all, apid_ro, waves, decided, unwired_literals(GO_ROOT))
    print(render(join(python, status, load_traffic(Path(argv[4])))))
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
