"""``python -m testing.pipeline_lab scenario view <run-dir> [--port N]``: a read-only page for one scenario run.

Stateless: everything on the page comes from the run directory, so copying the directory to another machine
and running ``view`` there gives the same page. No emulator, database, corpus or registry. Standard library
only; the page has no external assets and makes no request beyond this server. Loopback only, with the
day-replay inspector's access policy (``inspector/server.py``), and it never writes.

A run directory is either

- a run (``scenario run --keep``, layout in ``scenario/verdict.py``): ``run.json``, ``verdict.json`` and one
  directory per scenario holding ``result.json``, ``home.json`` and ``scenario.json``, and with ``--repeat N``
  the repeats 2..N in ``<name>/repeat-<k>/`` (each file optional; the page says which is missing), or
- a compare run (``scenario compare --keep``): one run per arm named in ``compare.json`` (legacy: ``base/``
  and ``head/``), or
- one scenario's directory (``result.json`` at its root).

Routes (JSON unless noted):
    GET /api/run                      layout, run.json, verdict.json, compare.json, scenarios with outcomes
    GET /api/scenarios/<name>[?repeat=k]
                                      {sides: {<run or arm name>: {result, home, scenario, verdict, repeats,
                                      repeat, missing}}}; ``verdict`` is the scenario's verdict.json row
    GET /, /static/<file>             the page (scenario.html, scenario.css, scenario.js)
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
from typing import Any, Iterable, Optional

from http.server import ThreadingHTTPServer

from testing.pipeline_lab.inspector.reader import BadRequest, NotFound
from testing.pipeline_lab.inspector.server import STATIC_DIR, InspectorHandler, _is_loopback

PAGE = 'scenario.html'
SCENARIO_FILES = ('result.json', 'home.json', 'scenario.json')
RUN_FILES = ('run.json', 'verdict.json')
SIDES = ('base', 'head')
SINGLE = 'run'
MAX_JSON_BYTES = 32 * 1024 * 1024
_NAME = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$')
# Failures first: the rail and the default selection read this order.
OUTCOME_ORDER = {'error': 0, 'failed': 1, 'nondeterministic': 1, 'xpass': 2, 'unknown': 3, 'xfail': 4, 'passed': 5}
_REPEAT = re.compile(r'^repeat-([2-9]|[1-9][0-9]{1,3})$')


def _read_json(path: Path) -> tuple[Any, Optional[str]]:
    """``(value, problem)``; ``problem`` is None when the file was read, else why not."""
    if not path.is_file():
        return None, 'missing'
    if path.stat().st_size > MAX_JSON_BYTES:
        return None, 'too large'
    try:
        return json.loads(path.read_text(encoding='utf-8')), None
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        return None, f'unreadable ({type(error).__name__})'


class RunDir:
    """Read-only view of one run directory; every path it opens resolves inside ``root``."""

    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        if not self.root.is_dir():
            raise NotFound(f'{root} is not a directory')

        try:
            self.compare, self.compare_problem = _read_json(self._inside(self.root / 'compare.json'))
        except BadRequest:
            self.compare, self.compare_problem = None, 'outside the run directory'
        self.arms = self._compare_arms()

    def _compare_arms(self) -> tuple[str, ...]:
        """Baseline first, then challengers in manifest order."""
        if isinstance(self.compare, dict) and self.compare.get('schema') == 2:
            entries = self.compare.get('arms')
            if isinstance(entries, list):
                names = [entry.get('name') if isinstance(entry, dict) else None for entry in entries]
                baseline = self.compare.get('baseline')
                if (
                    len(names) >= 2
                    and all(isinstance(name, str) and _NAME.fullmatch(name) for name in names)
                    and len(set(names)) == len(names)
                    and baseline in names
                ):
                    return (baseline, *(name for name in names if name != baseline))
        return SIDES if all((self.root / side).is_dir() for side in SIDES) else ()

    # ---- layout

    @property
    def kind(self) -> str:
        if self.arms:
            return 'compare'
        if (self.root / 'result.json').is_file() or (self.root / 'home.json').is_file():
            return 'scenario'
        return 'run'

    def sides(self) -> tuple[str, ...]:
        return self.arms or (SINGLE,)

    def _side_root(self, side: str) -> Path:
        if side not in self.sides():
            raise BadRequest(f'unknown side {side!r}')
        return self._inside(self.root / side) if self.arms else self.root

    def _inside(self, path: Path) -> Path:
        resolved = path.resolve()
        if resolved != self.root and self.root not in resolved.parents:
            raise BadRequest('path outside the run directory')
        return resolved

    def scenario_dir(self, side: str, name: str) -> Path:
        if not _NAME.match(name):
            raise BadRequest('bad scenario name')
        base = self._side_root(side)
        if self.kind == 'scenario':
            if name != self.single_name():
                raise NotFound(f'no scenario {name!r}')
            return self._inside(base)
        return self._inside(base / name)

    def single_name(self) -> str:
        result, _ = _read_json(self.root / 'result.json')
        name = result.get('scenario') if isinstance(result, dict) else None
        return str(name) if isinstance(name, str) and _NAME.match(name) else self.root.name

    def scenario_names(self, side: str) -> list[str]:
        if self.kind == 'scenario':
            return [self.single_name()]
        base = self._side_root(side)
        names = []
        for child in sorted(base.iterdir()) if base.is_dir() else []:
            if child.is_dir() and _NAME.match(child.name) and any((child / f).is_file() for f in SCENARIO_FILES):
                try:
                    self._inside(child)
                except BadRequest:
                    continue  # a link out of the run directory is not part of the run
                names.append(child.name)
        return names

    # ---- reads

    def run_files(self, side: str) -> dict[str, Any]:
        base = self._side_root(side)
        out: dict[str, Any] = {'missing': []}
        for name in RUN_FILES:
            value, problem = _read_json(self._inside(base / name)) if (base / name).exists() else (None, 'missing')
            out[name.split('.')[0]] = value
            if problem:
                out['missing'].append({'file': name, 'problem': problem})
        return out

    def repeats(self, folder: Path) -> list[int]:
        """Repeat numbers present (1 is the scenario directory itself; 2..N are ``repeat-<k>/``)."""
        found = [1]
        for child in folder.iterdir() if folder.is_dir() else []:
            match = _REPEAT.match(child.name)
            if match and child.is_dir() and (child / 'result.json').is_file():
                found.append(int(match.group(1)))
        return sorted(found)

    def scenario_bundle(self, side: str, name: str, repeat: int = 1) -> dict[str, Any]:
        folder = self.scenario_dir(side, name)
        if not folder.is_dir():
            raise NotFound(f'no scenario {name!r} in {side}')
        repeats = self.repeats(folder)
        if repeat not in repeats:
            raise NotFound(f'no repeat {repeat} of {name!r} in {side}')
        # scenario.json is written once per scenario (repeats share it).
        files = folder if repeat == 1 else self._inside(folder / f'repeat-{repeat}')
        bundle: dict[str, Any] = {'dir': str(files), 'missing': [], 'repeat': repeat, 'repeats': []}
        for file in SCENARIO_FILES:
            path = (folder if file == 'scenario.json' else files) / file
            value, problem = _read_json(self._inside(path)) if path.exists() else (None, 'missing')
            bundle[file.split('.')[0]] = value
            if problem:
                bundle['missing'].append({'file': file, 'problem': problem})
        result = bundle.get('result')
        if isinstance(result, dict) and 'stand_ins' in result and 'stand_in_notes' not in result:
            # A run written before per-run stand-in notes: word them from its own counters (scenario/standins.py).
            from testing.pipeline_lab.scenario import standins

            result['stand_in_notes'] = standins.stand_in_notes(result)
            result['audio_steps'] = standins.audio_steps(result)
        for k in repeats:
            result, _ = _read_json(folder / 'result.json' if k == 1 else folder / f'repeat-{k}' / 'result.json')
            outcome = result.get('outcome') if isinstance(result, dict) else None
            bundle['repeats'].append({'repeat': k, 'outcome': outcome if outcome in OUTCOME_ORDER else 'unknown'})
        verdict = self.run_files(side).get('verdict') if self.kind != 'scenario' else None
        bundle['verdict'] = _verdict_row(verdict, name)
        return bundle

    def outcome(self, side: str, name: str, verdict: Any) -> str:
        found = _verdict_outcome(verdict, name)
        if found:
            return found
        try:
            folder = self.scenario_dir(side, name)
        except (BadRequest, NotFound):
            return 'unknown'
        result, _ = _read_json(folder / 'result.json')
        value = result.get('outcome') if isinstance(result, dict) else None
        return str(value) if value in OUTCOME_ORDER else 'unknown'

    def overview(self) -> dict[str, Any]:
        kind = self.kind
        out: dict[str, Any] = {'kind': kind, 'root': str(self.root), 'sides': {}, 'missing': []}
        if kind == 'compare':
            out['arms'] = self.arms
            out['compare'] = self.compare
            if self.compare_problem:
                out['missing'].append({'file': 'compare.json', 'problem': self.compare_problem})
        names: list[str] = []
        for side in self.sides():
            files = self.run_files(side) if kind != 'scenario' else {'run': None, 'verdict': None, 'missing': []}
            side_names = self.scenario_names(side)
            outcomes = {n: self.outcome(side, n, files.get('verdict')) for n in side_names}
            out['sides'][side] = {**files, 'outcomes': outcomes}
            names += [n for n in side_names if n not in names]
        primary = self.arms[1] if self.arms else SINGLE

        def rank(name: str) -> tuple[int, str]:
            outcome = out['sides'][primary]['outcomes'].get(name, 'unknown')
            return OUTCOME_ORDER.get(outcome, 3), name

        out['scenarios'] = sorted(names, key=rank)
        return out

    def scenario(self, name: str, repeat: int = 1) -> dict[str, Any]:
        sides = {}
        for side in self.sides():
            try:
                sides[side] = self.scenario_bundle(side, name, repeat)
            except NotFound:
                sides[side] = None
        if not any(sides.values()):
            raise NotFound(f'no scenario {name!r}')
        return {'name': name, 'sides': sides}


def _verdict_row(verdict: Any, name: str) -> Optional[dict[str, Any]]:
    """The scenario's row of a ``scenario/verdict.py`` verdict (``{"scenarios": [{"name", ...}]}``), if any."""
    rows = verdict.get('scenarios') if isinstance(verdict, dict) else None
    if isinstance(rows, list):
        for row in rows:
            if isinstance(row, dict) and name in (row.get('name'), row.get('scenario')):
                return row
    return None


def _verdict_outcome(verdict: Any, name: str) -> Optional[str]:
    """A scenario's outcome from ``verdict.json``, for the shapes it may take: ``{"scenarios": [{"name"|
    "scenario", "outcome"}]}``, ``{"scenarios": {name: outcome | {"outcome"}}}`` or ``{name: outcome}``."""
    if not isinstance(verdict, dict):
        return None
    table = verdict.get('scenarios', verdict)
    value: Any = None
    if isinstance(table, list):
        for row in table:
            if isinstance(row, dict) and name in (row.get('name'), row.get('scenario')):
                value = row.get('outcome')
    elif isinstance(table, dict):
        value = table.get(name)
        if isinstance(value, dict):
            value = value.get('outcome')
    return str(value) if value in OUTCOME_ORDER else None


class ScenarioViewServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self,
        address: tuple[str, int],
        run: RunDir,
        *,
        allowed_hosts: Iterable[str] = (),
        allowed_logins: Iterable[str] = (),
        static_dir: Path = STATIC_DIR,
        quiet: bool = True,
    ):
        if not _is_loopback(address[0]):
            raise ValueError('the scenario view binds loopback only; use tailscale serve to reach it')
        self.run = run
        self.allowed_hosts = {h.lower() for h in allowed_hosts}
        self.allowed_logins = {login.strip().lower() for login in allowed_logins if login.strip()}
        self.static_dir = static_dir
        self.quiet = quiet
        super().__init__(address, ScenarioViewHandler)


class ScenarioViewHandler(InspectorHandler):
    """The inspector's plumbing and access policy, with the run directory's routes. Read-only."""

    server: ScenarioViewServer  # type: ignore[assignment]
    server_version = 'pipeline-lab-scenario-view'

    def _route_get(self, seg: list[str], query: dict[str, str]) -> None:
        run = self.server.run
        if not seg or seg == ['index.html']:
            return self._static(PAGE)
        if seg[0] == 'static' and len(seg) == 2:
            return self._static(seg[1])
        if seg == ['api', 'run']:
            return self._json(run.overview())
        if len(seg) == 3 and seg[:2] == ['api', 'scenarios']:
            raw = query.get('repeat') or '1'
            if not raw.isdigit() or not 1 <= int(raw) <= 9999:
                raise BadRequest('repeat is a number from 1')
            return self._json(run.scenario(seg[2], int(raw)))
        raise NotFound('not found')

    def do_POST(self) -> None:  # noqa: N802 - http.server naming
        self.close_connection = True
        self._error(405, 'the scenario view is read-only')


def make_server(root: Path, *, host: str = '127.0.0.1', port: int = 0, quiet: bool = True) -> ScenarioViewServer:
    return ScenarioViewServer((host, port), RunDir(root), quiet=quiet)


def serve(root: str, *, port: int = 0, host: str = '127.0.0.1', verbose: bool = False) -> int:
    path = Path(root).expanduser()
    if not path.is_dir():
        raise NotFound(f'{root}: no such run directory')
    server = make_server(path, host=host, port=port, quiet=not verbose)
    bound_host, bound_port = server.server_address[:2]
    print(json.dumps({'url': f'http://{bound_host}:{bound_port}/', 'pid': os.getpid(), 'run_dir': str(path)}))
    print(f'Scenario view: http://{bound_host}:{bound_port}/  (Ctrl-C to stop)', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
