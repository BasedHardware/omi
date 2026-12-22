#!/usr/bin/env python3
"""Read the B5 `prod-train` lock: is any prod deploy or config-train running or queued?

The shared backend-stack writers (backend train, listen Helm, LLM gateway,
config-train, sync cutover) take the GitHub Actions concurrency group `prod-train`.
Since 2026-12-02 (David, per-surface prod locks) Pusher, the batch/GPU workers and
Parakeet serialize on their own release's lock instead, but they still hold this
lock read: the ramp controller refuses while any prod writer runs.
GitHub exposes no API for a concurrency group, so the lock is read from its
holders: active runs of those workflows whose environment is prod. A run's
environment comes from the deployment GitHub records for its `environment:`
job, or from its pending approval. A run whose environment is not known yet is
reported as a holder (fail closed), because the group is taken when the run
starts, before any environment job. Each candidate run's own record decides whether it is still
active; only a completed record may drop it.

The run listings are read two ways and must account for each other: the status-filtered listing
is a search index, and during the 2026-12-02 Actions outage it counted a run it returned no
record for and omitted a run whose record said `waiting`. The second read is the workflow's whole
unfiltered history, so an old run the index drops is still seen. A count neither listing accounts
for fails the read (exit UNKNOWN).

    prod_train_lock.py status [--json]     exit 0 free, 10 held, 1 unknown

A prod build-only run of gcp_backend.yml writes no prod surface and takes its own
per-commit build group, not `prod-train` (David, 2026-12-01). The immutable Go image
publishes (listend-image-only, workerd-image-only, apid-image-only) do the same per artifact
and commit (David, 2026-12-12). Their run titles say `prod <mode> ... lock=build`, so they are not
holders when they run main's workflow.

The ramp controller (contract (g), lane 6) must refuse while `held` is true or
the read fails. Dispatchers should also check before dispatching: GitHub keeps
only one pending run per group, so a second queued prod deploy silently
replaces the first.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from typing import Any

REPO = 'BasedHardware/omi'
PROD_TRAIN_WORKFLOWS = frozenset(
    {
        '.github/workflows/config_train.yml',
        '.github/workflows/gcp_backend.yml',
        '.github/workflows/gcp_backend_listen_helm.yml',
        '.github/workflows/gcp_backend_pusher.yml',
        '.github/workflows/gcp_diarizer.yml',
        '.github/workflows/gcp_llm_gateway.yml',
        '.github/workflows/gcp_parakeet.yml',
        '.github/workflows/sync_ledger_fence_cutover.yml',
    }
)
ACTIVE_RUN_STATES = ('in_progress', 'queued', 'waiting', 'requested', 'pending')
ACTIVE_DEPLOYMENT_STATES = frozenset({'queued', 'in_progress', 'pending', 'waiting'})
# Runs GitHub lists as active that can never start and cannot be cancelled or deleted. One is skipped only
# while its immutable fields still match this fingerprint exactly and it shows no activity: zero jobs, no
# deployment, no pending deployment or approval. Any drift or failed read keeps it a holder (fail closed).
STUCK_RUNS: dict[int, dict[str, Any]] = {
    # Dec 7 2026 dispatch by Git-on-my-level: GitHub lists it queued with 0 jobs, but cancel answers
    # "completed", force-cancel 409, delete 403 (admin too) and the web UI "Failed to cancel workflow".
    # It held the lock from Dec 7 while the late_absorb crash fix #27939 waited (Nik approved, Dec 11).
    47900620327: {
        'run_attempt': 1,
        'head_sha': 'e42df4945fbcb219aad40dcee2a44dddf7046567',
        'head_branch': 'main',
        'path': '.github/workflows/gcp_backend.yml',
        'event': 'workflow_dispatch',
        'created_at': '2026-12-07T19:27:35Z',
        'updated_at': '2026-12-07T19:27:35Z',
        'run_started_at': '2026-12-07T19:27:35Z',
        'status': 'queued',
        'conclusion': None,
    },
}
RUN_URL = re.compile(r'/actions/runs/(\d+)')
# The run title's lock label comes from the same mode test as the concurrency group, so any source value
# (even one the workflow later rejects) takes the build group, not prod-train.
BUILD_ONLY_TITLE = re.compile(
    r'Deploy Backend \(prod (?:build-only|listend-image-only|workerd-image-only|apid-image-only) service=\S+ source=\S* lock=build '
)
EXIT_FREE, EXIT_UNKNOWN, EXIT_HELD = 0, 1, 10
RUN_PAGE_SIZE, MAX_RUN_PAGES = 100, 10
# The unfiltered history read: pages read per workflow at most, and how many at once. The busiest
# workflow is about 1,500 runs (15 pages). A history past the cap fails the read (exit UNKNOWN).
MAX_HISTORY_PAGES, HISTORY_READERS = 100, 8

Api = Callable[[str, Mapping[str, Any]], Any]


class LockReadError(RuntimeError):
    pass


@dataclass(frozen=True)
class Holder:
    run_id: int
    workflow: str
    status: str
    environment: str  # prod | unknown
    actor: str
    created_at: str
    url: str


@dataclass
class LockStatus:
    held: bool
    holders: list[Holder] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {'held': self.held, 'holders': [asdict(holder) for holder in self.holders]}


def gh_api(path: str, params: Mapping[str, Any]) -> Any:
    query = urllib.parse.urlencode(params)
    url = f'{path}?{query}' if query else path
    token = os.environ.get('GITHUB_TOKEN') or os.environ.get('GH_TOKEN')
    if token:
        request = urllib.request.Request(
            f'https://api.github.com{url}',
            headers={'Authorization': f'Bearer {token}', 'Accept': 'application/vnd.github+json'},
        )
        try:
            with urllib.request.urlopen(request, timeout=20) as response:  # noqa: S310 - fixed host
                return json.load(response)
        except OSError as exc:
            raise LockReadError(f'GitHub API {path}: {exc}') from exc
    proc = subprocess.run(['gh', 'api', url], capture_output=True, text=True, check=False, timeout=60)
    if proc.returncode != 0:
        raise LockReadError(f'gh api {path}: {proc.stderr.strip()[:200]}')
    return json.loads(proc.stdout or 'null')


def _run_id(url: Any) -> int | None:
    match = RUN_URL.search(str(url or ''))
    return int(match.group(1)) if match else None


def _environments_by_run(api: Api, since: str) -> dict[int, set[str]]:
    """Map run id -> environments of the deployments it created since `since` (ISO 8601)."""

    out: dict[int, set[str]] = {}
    for environment in ('prod', 'development'):
        deployments = api(f'/repos/{REPO}/deployments', {'environment': environment, 'per_page': 30}) or []
        for deployment in deployments:
            if str(deployment.get('created_at', '')) < since:
                continue
            statuses = api(f'/repos/{REPO}/deployments/{deployment["id"]}/statuses', {'per_page': 1}) or []
            for status in statuses[:1]:
                run_id = _run_id(status.get('log_url')) or _run_id(status.get('target_url'))
                if run_id is not None:
                    out.setdefault(run_id, set()).add(environment)
    return out


def _registered_workflows(api: Api) -> dict[str, int]:
    """path -> workflow id for workflows GitHub knows. A prod-train workflow GitHub does not list
    (not yet on the default branch) cannot be dispatched, so it has no runs to hold the lock."""

    out: dict[str, int] = {}
    total = 0
    for page in range(1, MAX_RUN_PAGES + 1):
        payload = api(f'/repos/{REPO}/actions/workflows', {'per_page': RUN_PAGE_SIZE, 'page': page}) or {}
        batch = payload.get('workflows') or []
        total = int(payload.get('total_count', len(out) + len(batch)))
        out.update({str(item['path']): int(item['id']) for item in batch})
        if len(batch) < RUN_PAGE_SIZE or len(out) >= total:
            break
    if len(out) < total:
        raise LockReadError(f'workflows: read {len(out)} of {total}')
    return out


def _pages(api: Api, path: str, workflow: str, params: Mapping[str, Any]) -> tuple[list[Mapping[str, Any]], int]:
    """Every record of one workflow-run listing, all pages, with the listing's own total_count.

    The listing is numbered by page, so a run created or removed during the read shifts every later
    page. A total_count that changes between pages fails the read (review SCA-6331, FIX-FIRST).
    """
    out: list[Mapping[str, Any]] = []
    total: int | None = None
    for page in range(1, MAX_RUN_PAGES + 1):
        payload = api(path, {'per_page': RUN_PAGE_SIZE, 'page': page, **params}) or {}
        batch = payload.get('workflow_runs') or []
        seen = int(payload.get('total_count', len(out) + len(batch)))
        if total is None:
            total = seen
        _steady(workflow, str(params.get('status', 'unfiltered')), total, seen)
        out.extend(batch)
        if len(batch) < RUN_PAGE_SIZE or len(out) >= total:
            break
    return out, total or 0


def _steady(workflow: str, listing: str, first: int, seen: int) -> None:
    if seen != first:
        raise LockReadError(f'{workflow} {listing}: page totals changed during the read ({first}, then {seen})')


def _page(api: Api, path: str, page: int) -> tuple[list[Mapping[str, Any]], int]:
    """One page of a workflow-run listing: (records, the listing's total_count)."""
    payload = api(path, {'per_page': RUN_PAGE_SIZE, 'page': page}) or {}
    return payload.get('workflow_runs') or [], int(payload.get('total_count', 0))


def _all_runs(api: Api, path: str, workflow: str) -> list[Mapping[str, Any]]:
    """The workflow's whole run history, unfiltered and newest first, every page.

    No time window. An active run can be days old (one parked at an environment gate), and if the
    status index drops such a run and its count, this listing is the only read that still has it
    (review SCA-6331 P1). A history that reaches the page cap before its own total_count fails the
    read. Pages after the first are read concurrently: the busiest workflow is about 1,500 runs.

    The pages must describe one unchanged listing: the same total_count on every page, and no run on
    two pages. A run created during the read would shift the later pages, repeat a row and push the
    oldest run off the last page while the row count still matches (review SCA-6331, FIX-FIRST).
    """
    out, total = _page(api, path, 1)
    if len(out) >= total:
        return out
    last = -(-total // RUN_PAGE_SIZE)
    if last > MAX_HISTORY_PAGES:
        raise LockReadError(f'{workflow} history: {total} runs exceed {MAX_HISTORY_PAGES} pages')
    with ThreadPoolExecutor(max_workers=HISTORY_READERS) as readers:
        for batch, seen in readers.map(lambda page: _page(api, path, page), range(2, last + 1)):
            _steady(workflow, 'unfiltered', total, seen)
            out.extend(batch)
    ids = [int(run['id']) for run in out]
    if len(set(ids)) != len(ids):
        raise LockReadError(f'{workflow} unfiltered: a run appears on two pages')
    if len(out) < total:
        raise LockReadError(f'{workflow} unfiltered: read {len(out)} of {total} runs')
    return out


def _active_runs(api: Api, workflow_id: int, workflow: str) -> list[Mapping[str, Any]]:
    """Every active run of one prod-train workflow, by two independent listings.

    The status-filtered listing is read per workflow and per state, all pages: a repo-wide page of
    100 active runs is newest-first, so under a CI backlog a long prod train ages off it and the lock
    would read FREE (M1 L07-1). That listing is a search index, and during the 2026-12-02 Actions
    outage it disagreed with the run records both ways: it counted one in_progress gcp_backend.yml
    run and returned no record for it, and it listed no gcp_diarizer.yml run while one's record said
    `waiting`, which alone would have read FREE.

    So the workflow's whole unfiltered history is read too, and the two are unioned. Every run the
    filtered listing counts must be a record in either listing; a count that is not fails the read
    (exit UNKNOWN) with the count it cannot account for.
    """

    path = f'/repos/{REPO}/actions/workflows/{workflow_id}/runs'
    listed: dict[int, Mapping[str, Any]] = {}
    short: tuple[str, int, int] | None = None  # first state whose listing ended short of its count
    counted = 0
    for state in ACTIVE_RUN_STATES:
        runs, total = _pages(api, path, workflow, {'status': state})
        listed.update({int(run['id']): run for run in runs})
        counted += total
        if len(runs) < total and short is None:
            short = state, len(runs), total
    extra = [
        run
        for run in _all_runs(api, path, workflow)
        if run.get('status') in ACTIVE_RUN_STATES and int(run['id']) not in listed
    ]
    if len(listed) + len(extra) < counted:
        state, read, total = short or (ACTIVE_RUN_STATES[0], len(listed), counted)
        raise LockReadError(f'{workflow} {state}: read {read} of {total} runs')
    return [*listed.values(), *extra]


def _run_record(api: Api, run_id: int) -> Mapping[str, Any] | None:
    """The run's own record. None only for a completed record of this run.

    Anything else fails the read: an empty body, another run's record, or a status this reader does
    not know is not evidence that the run stopped (review SCA-6331 P2)."""
    record = api(f'/repos/{REPO}/actions/runs/{run_id}', {})
    status = record.get('status') if isinstance(record, Mapping) else None
    if isinstance(record, Mapping) and record.get('id') == run_id:
        if status == 'completed':
            return None
        if status in ACTIVE_RUN_STATES:
            return record
    raise LockReadError(f'run {run_id}: record unreadable (status {status!r})')


def _outside_lock(run: Mapping[str, Any]) -> bool:
    """A build-only or Go image-only run of main's gcp_backend.yml, titled with its own build group, never holds prod-train.

    The title is the workflow's run-name, so only a run of the workflow on main is trusted: a branch copy
    could title a deploying run build-only."""

    path = str(run.get('path', ''))
    workflow, _, ref = path.partition('@')
    return (
        workflow == '.github/workflows/gcp_backend.yml'
        and ref in ('', 'refs/heads/main')
        and run.get('head_branch') == 'main'
        and bool(BUILD_ONLY_TITLE.match(str(run.get('display_title') or '')))
    )


def _inert_stuck_run(api: Api, run: Mapping[str, Any], envs: set[str]) -> bool:
    """True only for a listed stuck run that still matches its fingerprint and shows no activity.

    Raises LockReadError when an activity read returns anything but an empty answer's expected shape."""

    run_id = int(run['id'])
    fingerprint = STUCK_RUNS.get(run_id)
    if fingerprint is None or envs:
        return False
    if any(run.get(key) != value for key, value in fingerprint.items()):
        return False
    jobs = api(f'/repos/{REPO}/actions/runs/{run_id}/jobs', {'filter': 'all', 'per_page': 1})
    pending = api(f'/repos/{REPO}/actions/runs/{run_id}/pending_deployments', {})
    approvals = api(f'/repos/{REPO}/actions/runs/{run_id}/approvals', {})
    if not isinstance(jobs, Mapping) or not isinstance(jobs.get('total_count'), int):
        raise LockReadError(f'stuck run {run_id}: unreadable jobs')
    if not isinstance(pending, list) or not isinstance(approvals, list):
        raise LockReadError(f'stuck run {run_id}: unreadable pending deployments or approvals')
    return jobs['total_count'] == 0 and not pending and not approvals


def read_status(api: Api = gh_api) -> LockStatus:
    """Return the prod-train lock state. Raises LockReadError when GitHub cannot be read."""

    runs: dict[int, Mapping[str, Any]] = {}
    registered = _registered_workflows(api)
    for workflow in sorted(PROD_TRAIN_WORKFLOWS & registered.keys()):
        for listed in _active_runs(api, registered[workflow], workflow):
            run = _run_record(api, int(listed['id']))
            # Prod is reachable only through workflow_dispatch (environment input); push and
            # workflow_run entry points always target development.
            if run and run.get('event') == 'workflow_dispatch' and not _outside_lock(run):
                runs[int(run['id'])] = run
    if not runs:
        return LockStatus(held=False)
    since = min(str(run.get('created_at', '')) for run in runs.values())
    environments = _environments_by_run(api, since)
    holders: list[Holder] = []
    for run_id, run in sorted(runs.items()):
        envs = set(environments.get(run_id, set()))
        if run.get('status') == 'waiting':
            pending = api(f'/repos/{REPO}/actions/runs/{run_id}/pending_deployments', {}) or []
            envs |= {str((item.get('environment') or {}).get('name')) for item in pending}
        if _inert_stuck_run(api, run, envs):
            continue
        if 'prod' in envs:
            environment = 'prod'
        elif envs:
            continue  # development only: never holds prod-train
        else:
            environment = 'unknown'
        holders.append(
            Holder(
                run_id=run_id,
                workflow=str(run.get('path', '')).rsplit('/', 1)[-1],
                status=str(run.get('status')),
                environment=environment,
                actor=str((run.get('triggering_actor') or run.get('actor') or {}).get('login', '')),
                created_at=str(run.get('created_at', '')),
                url=str(run.get('html_url', '')),
            )
        )
    return LockStatus(held=bool(holders), holders=holders)


def main(argv: Sequence[str] | None = None, *, api: Api = gh_api) -> int:
    parser = argparse.ArgumentParser(description='Read the B5 prod-train lock.')
    sub = parser.add_subparsers(dest='command', required=True)
    status = sub.add_parser('status')
    status.add_argument('--json', action='store_true')
    args = parser.parse_args(argv)
    try:
        result = read_status(api)
    except (LockReadError, KeyError, TypeError, ValueError) as exc:
        print(f'UNKNOWN: {exc}', file=sys.stderr)
        return EXIT_UNKNOWN
    if args.json:
        print(json.dumps(result.as_dict(), indent=2, sort_keys=True))
    elif result.held:
        for holder in result.holders:
            print(
                f'HELD by {holder.workflow} run {holder.run_id} ({holder.status}, env={holder.environment}, actor={holder.actor})'
            )
    else:
        print('FREE')
    return EXIT_HELD if result.held else EXIT_FREE


if __name__ == '__main__':
    raise SystemExit(main())
