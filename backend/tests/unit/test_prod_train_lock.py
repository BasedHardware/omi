"""B5: reading the prod-train lock from GitHub run and deployment state."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))

import prod_train_lock as lock  # noqa: E402

WORKFLOWS = '/repos/BasedHardware/omi/actions/workflows'


def _run(run_id, workflow, status='in_progress', event='workflow_dispatch', created='2026-10-19T06:00:00Z'):
    return {
        'id': run_id,
        'path': f'.github/workflows/{workflow}',
        'status': status,
        'event': event,
        'created_at': created,
        'html_url': f'https://github.com/BasedHardware/omi/actions/runs/{run_id}',
        'triggering_actor': {'login': 'lead'},
    }


class FakeApi:
    """Keys of `counts` and `unfiltered_total` name the workflow file, e.g. `gcp_backend.yml`. `counts`
    overrides the status index's total_count for (workflow, state); `unlisted` are runs the status-filtered
    listing returns no record for; `unfiltered_total` overrides the unfiltered listing's total_count;
    `records` patches a run's own record."""

    def __init__(
        self,
        runs,
        deployments=None,
        pending=None,
        registered=None,
        counts=None,
        unlisted=(),
        records=None,
        raw_records=None,
        unfiltered_total=None,
    ):
        self.runs = runs
        self.registered = registered
        self.deployments = deployments or {}  # env -> [(id, created_at, run_id)]
        self.pending = pending or {}
        self.counts = counts or {}
        self.unlisted = set(unlisted)
        self.records = records or {}
        self.raw_records = raw_records or {}  # id -> the record as GitHub returned it, unpatched
        self.unfiltered_total = unfiltered_total or {}
        self.after_page = None  # called with the listing params after each run-listing page is cut
        self.calls = []

    def __call__(self, path, params):
        self.calls.append((path, dict(params)))
        if path == WORKFLOWS:
            paths = (
                sorted(lock.PROD_TRAIN_WORKFLOWS | {r['path'] for r in self.runs})
                if self.registered is None
                else self.registered
            )
            return {'total_count': len(paths), 'workflows': [{'id': i, 'path': p} for i, p in enumerate(paths)]}
        if path.startswith(WORKFLOWS + '/') and path.endswith('/runs'):
            paths = (
                sorted(lock.PROD_TRAIN_WORKFLOWS | {r['path'] for r in self.runs})
                if self.registered is None
                else self.registered
            )
            workflow = paths[int(path[len(WORKFLOWS) + 1 :].split('/')[0])]
            if 'status' in params:  # the search index: newest-first page of one state
                state = params['status']
                matched = [
                    r
                    for r in self.runs
                    if r['status'] == state and r['path'] == workflow and r['id'] not in self.unlisted
                ]
                total = self.counts.get((workflow.rsplit('/', 1)[-1], state), len(matched))
            else:  # the unfiltered listing, newest first
                matched = [r for r in self.runs if r['path'] == workflow]
                total = self.unfiltered_total.get(workflow.rsplit('/', 1)[-1], len(matched))
            size, page = params['per_page'], params['page']
            response = {'total_count': total, 'workflow_runs': matched[(page - 1) * size : page * size]}
            if self.after_page is not None:
                self.after_page(params)
            return response
        if path.endswith('/pending_deployments'):
            return [{'environment': {'name': env}} for env in self.pending.get(int(path.split('/')[-2]), [])]
        if path.startswith('/repos/BasedHardware/omi/actions/runs/'):
            run_id = int(path.rsplit('/', 1)[-1])
            if run_id in self.raw_records:
                return self.raw_records[run_id]
            run = next(r for r in self.runs if r['id'] == run_id)
            return {**run, **self.records.get(run_id, {})}
        if path == '/repos/BasedHardware/omi/deployments':
            return [{'id': d, 'created_at': c} for d, c, _ in self.deployments.get(params['environment'], [])]
        if path.endswith('/statuses'):
            deployment_id = int(path.split('/')[-2])
            for items in self.deployments.values():
                for d, _, run_id in items:
                    if d == deployment_id:
                        return [
                            {
                                'state': 'in_progress',
                                'log_url': f'https://github.com/BasedHardware/omi/actions/runs/{run_id}/job/1',
                            }
                        ]
            return []
        raise AssertionError(path)


def test_free_when_no_prod_train_workflow_is_active():
    api = FakeApi([_run(1, 'gcp_frontend.yml')])
    assert lock.read_status(api).held is False


def test_prod_backend_train_holds_the_lock():
    api = FakeApi([_run(7, 'gcp_backend.yml')], {'prod': [(70, '2026-10-19T06:01:00Z', 7)]})
    status = lock.read_status(api)
    assert status.held and [(h.run_id, h.environment, h.workflow) for h in status.holders] == [
        (7, 'prod', 'gcp_backend.yml')
    ]


def test_development_dispatch_and_push_runs_never_hold_it():
    api = FakeApi(
        [_run(8, 'gcp_backend.yml'), _run(9, 'gcp_backend_listen_helm.yml', event='push')],
        {'development': [(80, '2026-10-19T06:01:00Z', 8)]},
    )
    assert lock.read_status(api).held is False


def test_unknown_environment_fails_closed():
    """The group is taken at run start, before any environment job records a deployment."""

    api = FakeApi([_run(5, 'gcp_parakeet.yml', status='queued')])
    status = lock.read_status(api)
    assert status.held and status.holders[0].environment == 'unknown'


def test_run_waiting_on_prod_approval_holds_it():
    api = FakeApi([_run(6, 'config_train.yml', status='waiting')], pending={6: ['prod']})
    assert lock.read_status(api).holders[0].environment == 'prod'


def test_old_deployments_are_not_scanned():
    api = FakeApi([_run(7, 'gcp_backend.yml')], {'prod': [(1, '2026-10-18T00:00:00Z', 7)]})
    lock.read_status(api)
    assert not any(path.endswith('/statuses') for path, _ in api.calls)


@pytest.mark.parametrize(
    'api, code',
    [
        (FakeApi([]), lock.EXIT_FREE),
        (FakeApi([_run(5, 'gcp_parakeet.yml')]), lock.EXIT_HELD),
    ],
)
def test_cli_exit_codes(api, code):
    assert lock.main(['status'], api=api) == code


def test_cli_read_failure_is_unknown():
    def broken(path, params):
        raise lock.LockReadError('rate limited')

    assert lock.main(['status'], api=broken) == lock.EXIT_UNKNOWN


def test_lock_workflow_list_matches_the_concurrency_policy():
    policy = (Path(__file__).resolve().parents[3] / '.github/scripts/check-deployment-concurrency.py').read_text()
    # Every prod writer holds the ramp: both shared planes and the independent GKE releases.
    audited = policy.split('PROD_LOCKS = {', 1)[1].split('\n}', 1)[0]
    audited += policy.split('SURFACE_WRITERS = {', 1)[1].split('\n}', 1)[0]
    for path in lock.PROD_TRAIN_WORKFLOWS:
        assert f'"{path.rsplit("/", 1)[-1]}":' in audited


def test_an_old_prod_train_behind_a_full_page_still_holds_it():
    """M1 L07-1: a long train must not age off the first page of active runs."""
    newer = [_run(1000 + i, 'gcp_backend.yml', event='push') for i in range(150)]
    old = _run(7, 'gcp_backend.yml', created='2026-10-19T01:00:00Z')
    api = FakeApi(newer + [old], {'prod': [(70, '2026-10-19T01:01:00Z', 7)]})
    status = lock.read_status(api)
    assert status.held and [h.run_id for h in status.holders] == [7]


def test_a_listing_short_of_its_total_count_is_unknown():
    def truncated(path, params):
        if path.endswith('/workflows'):
            return {'total_count': 1, 'workflows': [{'id': 1, 'path': '.github/workflows/gcp_backend.yml'}]}
        if path.endswith('/runs'):
            return {'total_count': 5, 'workflow_runs': []}
        return []

    assert lock.main(['status'], api=truncated) == lock.EXIT_UNKNOWN


def test_a_prod_train_workflow_github_does_not_list_has_no_runs():
    api = FakeApi([], registered=['.github/workflows/gcp_backend.yml'])
    assert lock.read_status(api).held is False
    assert not any('/workflows/' in path and path.endswith('/runs') and 'config_train' in path for path, _ in api.calls)


SOURCE = 'a' * 40


def _titled(run_id, title, *, branch='main'):
    run = _run(run_id, 'gcp_backend.yml')
    run.update({'display_title': title, 'head_branch': branch})
    return run


def test_build_only_run_of_main_takes_its_own_group_not_the_lock():
    """David 2026-12-01: build-only writes no prod surface, so it never holds prod-train."""

    for source in (SOURCE, 'abc1234', ''):
        title = f'Deploy Backend (prod build-only service=all source={source} lock=build images=default eligibility=proof) by omi-deployer'
        api = FakeApi([_titled(11, title)], {'prod': [(110, '2026-10-19T06:01:00Z', 11)]})
        assert lock.read_status(api).held is False, source


@pytest.mark.parametrize('mode', ['listend-image-only', 'workerd-image-only', 'apid-image-only'])
def test_go_image_publish_of_main_takes_its_own_group_not_the_lock(mode):
    """David 2026-12-12: immutable Go image publishes dedupe per artifact and commit, never on prod-train."""

    title = f'Deploy Backend (prod {mode} service=all source={SOURCE} lock=build images=default eligibility=proof) by x'
    api = FakeApi([_titled(13, title)], {'prod': [(130, '2026-10-19T06:01:00Z', 13)]})
    assert lock.read_status(api).held is False


@pytest.mark.parametrize(
    'title,branch',
    [
        # a build-only run started before the change took prod-train and still holds it
        (
            f'Deploy Backend (prod build-only service=all source={SOURCE} lock=prod-train images=default eligibility=proof) by x',
            'main',
        ),
        # a deploy keeps prod-train
        (
            f'Deploy Backend (prod deploy service=all source={SOURCE} lock=prod-train images=default eligibility=proof) by x',
            'main',
        ),
        # a Go image publish started before the change took prod-train and still holds it
        (
            f'Deploy Backend (prod workerd-image-only service=all source={SOURCE} lock=prod-train images=default eligibility=proof) by x',
            'main',
        ),
        # workerd-install mutates GKE and keeps prod-train
        (
            f'Deploy Backend (prod workerd-install service=all source={SOURCE} lock=prod-train images=default eligibility=proof) by x',
            'main',
        ),
        # apid-install and apid-rollback mutate GKE and keep prod-train (SCA-9016)
        (
            f'Deploy Backend (prod apid-install service=all source={SOURCE} lock=prod-train images=default eligibility=proof) by x',
            'main',
        ),
        (
            f'Deploy Backend (prod apid-rollback service=all source={SOURCE} lock=prod-train images=default eligibility=proof) by x',
            'main',
        ),
        # a branch copy of the workflow could title a deploying run apid-image-only
        (
            f'Deploy Backend (prod apid-image-only service=all source={SOURCE} lock=build images=default eligibility=proof) by x',
            'feature',
        ),
        # a branch copy of the workflow could title a deploying run image-only
        (
            f'Deploy Backend (prod workerd-image-only service=all source={SOURCE} lock=build images=default eligibility=proof) by x',
            'feature',
        ),
        # a branch copy of the workflow could title a deploying run build-only
        (
            f'Deploy Backend (prod build-only service=all source={SOURCE} lock=build images=default eligibility=proof) by x',
            'feature',
        ),
    ],
)
def test_other_backend_runs_still_hold_the_lock(title, branch):
    api = FakeApi([_titled(12, title, branch=branch)], {'prod': [(120, '2026-10-19T06:01:00Z', 12)]})
    assert lock.read_status(api).held is True


STUCK_ID = 47900620327


def _stuck_run(**changes):
    run = {
        'id': STUCK_ID,
        'html_url': f'https://github.com/BasedHardware/omi/actions/runs/{STUCK_ID}',
        'triggering_actor': {'login': 'Git-on-my-level'},
        **lock.STUCK_RUNS[STUCK_ID],
    }
    run.update(changes)
    return run


class StuckApi(FakeApi):
    def __init__(self, runs, jobs=0, approvals=(), fail=None, **kwargs):
        super().__init__(runs, **kwargs)
        self.jobs, self.approvals, self.fail = jobs, list(approvals), fail

    def __call__(self, path, params):
        if self.fail and path.endswith(self.fail):
            raise lock.LockReadError(f'boom {path}')
        if path.endswith('/jobs'):
            return self.jobs if isinstance(self.jobs, dict) else {'total_count': self.jobs, 'jobs': []}
        if path.endswith('/approvals'):
            self.calls.append((path, dict(params)))
            return self.approvals
        return super().__call__(path, params)


def test_an_inert_listed_stuck_run_leaves_the_lock_free():
    assert lock.read_status(StuckApi([_stuck_run()])).held is False


def test_another_queued_run_beside_the_stuck_one_still_holds_it():
    status = lock.read_status(StuckApi([_stuck_run(), _run(5, 'gcp_backend.yml', status='queued')]))
    assert [h.run_id for h in status.holders] == [5]


@pytest.mark.parametrize(
    'changes',
    [
        {'status': 'in_progress'},
        {'run_attempt': 2},
        {'updated_at': '2026-12-11T08:00:00Z'},
        {'head_sha': '0' * 40},
        {'conclusion': 'cancelled'},
    ],
)
def test_any_drift_from_the_fingerprint_holds_it(changes):
    status = lock.read_status(StuckApi([_stuck_run(**changes)]))
    assert [h.run_id for h in status.holders] == [STUCK_ID]


@pytest.mark.parametrize(
    'kwargs',
    [
        {'jobs': 1},
        {'approvals': [{'state': 'approved'}]},
        {'pending': {STUCK_ID: ['prod']}},
        {'deployments': {'prod': [(90, '2026-12-08T00:00:00Z', STUCK_ID)]}},
    ],
)
def test_any_activity_on_the_stuck_run_holds_it(kwargs):
    assert lock.read_status(StuckApi([_stuck_run()], **kwargs)).holders[0].run_id == STUCK_ID


@pytest.mark.parametrize('fail', ['/jobs', '/approvals', '/pending_deployments'])
def test_a_failed_activity_read_is_unknown(fail):
    with pytest.raises(lock.LockReadError):
        lock.read_status(StuckApi([_stuck_run()], fail=fail))
    assert lock.main(['status'], api=StuckApi([_stuck_run()], fail=fail)) == lock.EXIT_UNKNOWN


def test_an_unreadable_jobs_answer_is_unknown():
    with pytest.raises(lock.LockReadError):
        lock.read_status(StuckApi([_stuck_run()], jobs={'jobs': []}))


def test_title_modes_match_the_workflow_build_lanes():
    """The run-name's lock=build modes, the concurrency group's off-train modes and BUILD_ONLY_TITLE agree."""

    import re

    import yaml

    workflow = Path(__file__).resolve().parents[3] / '.github/workflows/gcp_backend.yml'
    doc = yaml.safe_load(workflow.read_text())
    build_branch = re.search(r"inputs\.environment == 'prod' && \(([^)]*)\) && 'build'", doc['run-name'])
    assert build_branch, 'run-name lost its lock=build branch'
    titled = set(re.findall(r"inputs\.mode == '([a-z-]+)'", build_branch.group(1)))
    group = (
        doc['concurrency']['group']
        .split("'deploy-gke-apid-workerd-prod'")[0]
        .rsplit(' || github.event.inputs.environment', 1)[0]
    )
    grouped = set(re.findall(r"github\.event\.inputs\.mode == '([a-z-]+)'", group))
    trusted = set(re.search(r'\(\?:([^)]*)\)', lock.BUILD_ONLY_TITLE.pattern).group(1).split('|'))
    assert titled == grouped == trusted == {'build-only', 'listend-image-only', 'workerd-image-only', 'apid-image-only'}
    # The deployer matches runs by the lock in the title, so apid and workerd keep the names they had
    # before they shared one group.
    concurrency = doc['concurrency']
    title_modes = {}
    for release in ('apid', 'workerd'):
        clause = doc['run-name'].split(f" && 'deploy-gke-{release}-prod'")[0].rsplit('&& (', 1)[1]
        title_modes[release] = set(re.findall(r"mode == '([a-z-]+)'", clause))
        assert title_modes[release] and all(mode.startswith(release) for mode in title_modes[release])
    group_modes, queue_modes = (
        set(re.findall(r"mode == '([a-z-]+)'", text.split(end)[0].rsplit('&& (', 1)[1]))
        for text, end in (
            (concurrency['group'], " && 'deploy-gke-apid-workerd-prod'"),
            (concurrency['queue'], " && 'max'"),
        )
    )
    assert group_modes == queue_modes == title_modes['apid'] | title_modes['workerd']


# 2026-12-02 Actions outage: the status-filtered listing is a search index and disagreed with the run
# records both ways, so the reader crosses it with the unfiltered listing and each run's own record.
TODAY = '2026-12-02T15:56:35Z'
BUILD_ONLY_TITLE = (
    f'Deploy Backend (prod build-only service=all source={SOURCE} lock=build images=default '
    'eligibility=proof) by omi-deployer@omi-control-01'
)
PHANTOM_COUNT = {('gcp_backend.yml', 'in_progress'): 1}


def test_a_count_with_no_record_is_accounted_by_the_unfiltered_listing():
    """The index counted one in_progress backend run; the unfiltered listing had it, as `queued`."""
    run = _run(46920749574, 'gcp_backend.yml', status='queued', created=TODAY)
    api = FakeApi([run], counts=PHANTOM_COUNT, unlisted={46920749574})
    status = lock.read_status(api)
    assert [(h.run_id, h.status, h.environment) for h in status.holders] == [(46920749574, 'queued', 'unknown')]


def test_a_build_only_run_behind_a_phantom_count_reads_free():
    """The 17:47Z state: the only active run was a build-only run, which takes its own group."""
    run = _titled(46920749574, BUILD_ONLY_TITLE)
    run.update(status='queued', created_at=TODAY)
    api = FakeApi([run], counts=PHANTOM_COUNT, unlisted={46920749574}, pending={46920749574: ['prod']})
    assert lock.read_status(api).held is False


def test_a_waiting_run_the_index_omits_does_not_read_free():
    """The index listed no diarizer run while one's record said `waiting` at the prod gate."""
    run = _run(46932639985, 'gcp_diarizer.yml', status='waiting', created='2026-12-02T17:16:22Z')
    api = FakeApi([run], unlisted={46932639985}, pending={46932639985: ['prod']})
    status = lock.read_status(api)
    assert [(h.run_id, h.status, h.environment) for h in status.holders] == [(46932639985, 'waiting', 'prod')]


def test_a_count_neither_listing_accounts_for_is_unknown(capsys):
    api = FakeApi([], counts=PHANTOM_COUNT)
    assert lock.main(['status'], api=api) == lock.EXIT_UNKNOWN
    assert 'gcp_backend.yml in_progress: read 0 of 1 runs' in capsys.readouterr().err


def test_an_unfiltered_listing_that_stops_short_of_its_count_is_unknown():
    runs = [_run(20 + i, 'gcp_backend.yml', created=TODAY) for i in range(3)]
    api = FakeApi(runs, unfiltered_total={'gcp_backend.yml': 500})
    with pytest.raises(lock.LockReadError, match='gcp_backend.yml unfiltered: read 3 of 500 runs'):
        lock.read_status(api)


def test_the_run_record_decides_whether_a_listed_run_is_still_active():
    """A listing can still show a run the record has already completed; the record decides."""
    run = _run(7, 'gcp_backend.yml')
    api = FakeApi([run], records={7: {**run, 'status': 'completed', 'conclusion': 'success'}})
    assert lock.read_status(api).held is False


def test_an_old_active_run_the_index_still_lists_holds_it():
    """Older than any recent window, and listed by the index: both reads reach it."""
    old = _run(7, 'gcp_backend.yml', status='waiting', created='2026-11-28T06:00:00Z')
    newer = [_run(100 + i, 'gcp_backend.yml', event='push', status='completed') for i in range(3)]
    api = FakeApi(newer + [old], pending={7: ['prod']})
    status = lock.read_status(api)
    assert [(h.run_id, h.environment) for h in status.holders] == [(7, 'prod')]


# Review SCA-6331, at head 09ff9a1e: two ways the reader read FREE with a prod writer at the gate.
def test_an_old_active_run_the_index_omits_beyond_the_first_page_still_holds_it():
    """P1. The index dropped the run and its count. The unfiltered listing has it, but only after a page
    that ends older than the old 48 h window, so the windowed scan stopped before it."""
    recent = [_run(1000 + i, 'gcp_backend_listen_helm.yml', event='push', status='completed') for i in range(100)]
    older = [
        _run(2000 + i, 'gcp_backend_listen_helm.yml', event='push', status='completed', created='2026-11-20T06:00:00Z')
        for i in range(100)
    ]
    old = _run(7, 'gcp_backend_listen_helm.yml', status='waiting', created='2026-11-19T06:00:00Z')
    api = FakeApi(recent + older + [old], unlisted={7}, pending={7: ['prod']})
    status = lock.read_status(api)
    assert [(h.run_id, h.environment) for h in status.holders] == [(7, 'prod')]


@pytest.mark.parametrize(
    'record',
    [
        {},
        [],
        {'id': 7, 'status': 'action_required'},
        {'id': 7},
        {'id': 8, 'status': 'completed'},
    ],
    ids=['empty', 'list', 'unknown-status', 'no-status', 'another-run'],
)
def test_a_run_record_that_is_not_a_known_state_is_unknown(record):
    """P2. Only a completed record of the same run may drop a listed run from the holders."""
    run = _run(7, 'gcp_backend.yml')
    api = FakeApi([run], raw_records={7: record})
    with pytest.raises(lock.LockReadError, match='run 7'):
        lock.read_status(api)


def test_a_history_longer_than_the_page_cap_is_unknown():
    runs = [_run(i, 'gcp_backend.yml', event='push', status='completed') for i in range(3)]
    api = FakeApi(runs, unfiltered_total={'gcp_backend.yml': lock.RUN_PAGE_SIZE * (lock.MAX_HISTORY_PAGES + 1)})
    with pytest.raises(lock.LockReadError, match='gcp_backend.yml history'):
        lock.read_status(api)


# SCA-6331 FIX-FIRST at 3184466c: the listing is page-number paginated, so a run created during the
# read shifts every later page by one row.
def _two_pages(workflow, status, event):
    return [_run(1000 + i, workflow, status=status, event=event) for i in range(199)]


def test_a_run_created_during_the_history_read_is_unknown():
    """Page 2 repeats page 1's last row and the oldest active run falls off the last page, while the
    row count still matches page 1's total."""
    old = _run(7, 'gcp_backend_listen_helm.yml', status='waiting', created='2026-11-19T06:00:00Z')
    api = FakeApi(_two_pages('gcp_backend_listen_helm.yml', 'completed', 'push') + [old], unlisted={7})
    api.pending = {7: ['prod']}

    def arrive(params):
        if 'status' not in params and params['page'] == 1:
            api.runs.insert(0, _run(5000, 'gcp_backend_listen_helm.yml', status='completed', event='push'))

    api.after_page = arrive
    with pytest.raises(lock.LockReadError, match='gcp_backend_listen_helm.yml unfiltered: page totals changed'):
        lock.read_status(api)


def test_a_repeated_row_with_steady_totals_is_unknown():
    """The same shift behind a total_count that does not move: no row may appear on two pages."""
    old = _run(7, 'gcp_backend_listen_helm.yml', status='waiting', created='2026-11-19T06:00:00Z')
    api = FakeApi(
        _two_pages('gcp_backend_listen_helm.yml', 'completed', 'push') + [old],
        unlisted={7},
        unfiltered_total={'gcp_backend_listen_helm.yml': 200},
    )
    api.pending = {7: ['prod']}

    def arrive(params):
        if 'status' not in params and params['page'] == 1:
            api.runs.insert(0, _run(5000, 'gcp_backend_listen_helm.yml', status='completed', event='push'))

    api.after_page = arrive
    with pytest.raises(lock.LockReadError, match='gcp_backend_listen_helm.yml unfiltered: a run appears on two pages'):
        lock.read_status(api)


def test_a_run_created_during_a_status_listing_read_is_unknown():
    api = FakeApi(_two_pages('gcp_backend.yml', 'in_progress', 'push'))

    def arrive(params):
        if params.get('status') == 'in_progress' and params['page'] == 1:
            api.runs.insert(0, _run(5000, 'gcp_backend.yml', status='in_progress', event='push'))

    api.after_page = arrive
    with pytest.raises(lock.LockReadError, match='gcp_backend.yml in_progress: page totals changed'):
        lock.read_status(api)
