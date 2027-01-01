"""SCA-6050 Phase 0: who wakes the v3 builder, and what each reconcile delivery wrote. Observation only.

* Every production call of ``triggers.enqueue/changed/enqueue_pending/enqueue_summary`` (direct, or the
  function handed to ``run_blocking``/``partial``) passes ``source=`` as a literal from the closed enum.
* Each create attempt is counted once (wrappers do not double count); the ``-late-`` follow-up is its own
  attempt under ``late_follow_up``.
* A delivery is ``lease_only`` only when every write it committed was lease claim/renew/release
  bookkeeping on a lease document. A two-write delivery that wrote anything else is ``work``.
"""

import ast
import gc
import hashlib
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml
from fastapi import Request
from google.cloud.firestore_v1.types import Write

from config import reliability_experiments
from database import conversations_v3_leases as leases
from database import firestore_write_probe as probe
from routers import conversations_v3_tasks as route
from utils.conversations.v3 import service, triggers, wake_attribution
from utils.executors import db_executor, run_blocking

BACKEND = Path(__file__).resolve().parents[2]
TARGETS = frozenset({'enqueue', 'changed', 'enqueue_pending', 'enqueue_summary'})
TRIGGERS_MODULE = 'utils.conversations.v3.triggers'
NOW = datetime(2026, 12, 9, 12, 0, 20, tzinfo=timezone.utc)


# ---- every production call site names its source -------------------------------------------------


_IMPORT_TRIGGERS_RE = re.compile(rb'conversations\.v3\s+import\s*(?:\([^)]*\btriggers\b|[^\n]*\btriggers\b)')


def _production_files():
    skip = {'tests', 'testing', '.venv', 'scripts', 'node_modules', '__pycache__'}
    stack = [(str(BACKEND), True)]
    while stack:
        current, is_root = stack.pop()
        with os.scandir(current) as entries:
            for entry in entries:
                name = entry.name
                if name.startswith('.'):
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if name == '__pycache__' or (is_root and name in skip):
                        continue
                    stack.append((entry.path, False))
                elif name.endswith('.py'):
                    with open(entry.path, 'rb') as handle:
                        raw = handle.read()
                    if (
                        name == 'triggers.py'
                        or b'v3.triggers' in raw
                        or (b'triggers' in raw and _IMPORT_TRIGGERS_RE.search(raw) is not None)
                    ):
                        yield Path(entry.path), raw.decode('utf-8', 'ignore')


_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)


def _has_triggers_text(node, lines):
    start = getattr(node, 'lineno', None)
    end = getattr(node, 'end_lineno', None)
    if start is None or end is None:
        return True
    return any('triggers' in line for line in lines[start - 1 : end])


def _collect_scope_bindings(root_node, is_triggers, lines):
    """Per function/module scope: imported target names, imported triggers module aliases, and local shadows."""
    imported, modules, local = {}, {}, {}
    if is_triggers:
        imported[None] = {name: name for name in TARGETS}

    def collect(node, scope, outer_bound):
        if isinstance(node, ast.ImportFrom):
            if node.module == TRIGGERS_MODULE:
                for alias in node.names:
                    if alias.name in TARGETS:
                        imported.setdefault(scope, {})[alias.asname or alias.name] = alias.name
            elif node.module == 'utils.conversations.v3':
                for alias in node.names:
                    if alias.name == 'triggers':
                        modules.setdefault(scope, set()).add(alias.asname or alias.name)
            return
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            local.setdefault(scope, set()).add(node.id)
            return
        if isinstance(node, ast.arg):
            local.setdefault(scope, set()).add(node.arg)
            return
        if isinstance(node, _FUNCTIONS):
            if not outer_bound and not _has_triggers_text(node, lines):
                return
            for child in ast.iter_child_nodes(node):
                collect(child, node, outer_bound or scope in imported or scope in modules)
            return
        now_bound = outer_bound or scope in imported or scope in modules
        for child in ast.iter_child_nodes(node):
            collect(child, scope, now_bound)

    collect(root_node, None, is_triggers)
    return imported, modules, local


def _resolve(name, scopes, imported, modules, local):
    """('function', target) | ('module', None) | None, by the innermost scope that binds ``name``."""
    for scope in reversed(scopes):
        if name in imported.get(scope, {}):
            return 'function', imported[scope][name]
        if name in modules.get(scope, set()):
            return 'module', None
        if name in local.get(scope, set()):
            return None
    return None


def _call_sites():
    """(where, target, source node or marker, enclosing function) for every reference to a target."""
    found = []
    for path, text in _production_files():
        tree = ast.parse(text)
        rel = path.relative_to(BACKEND)
        is_triggers = rel.as_posix() == 'utils/conversations/v3/triggers.py'
        lines = text.splitlines()
        imported, modules, local = _collect_scope_bindings(tree, is_triggers, lines)
        if not imported and not modules:
            continue
        func_names = {name for scope_map in imported.values() for name in scope_map}
        mod_names = {name for scope_set in modules.values() for name in scope_set}
        bound_scopes = set(imported) | set(modules)
        scopes = [None]

        def scan(node, parent, active):
            target = None
            if active:
                if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id in func_names:
                    bound = _resolve(node.id, scopes, imported, modules, local)
                    target = bound[1] if bound and bound[0] == 'function' else None
                elif (
                    isinstance(node, ast.Attribute)
                    and node.attr in TARGETS
                    and isinstance(node.value, ast.Name)
                    and node.value.id in mod_names
                ):
                    bound = _resolve(node.value.id, scopes, imported, modules, local)
                    target = node.attr if bound and bound[0] == 'module' else None
                if target is not None:
                    where = f'{rel}:{node.lineno}'
                    if not isinstance(parent, ast.Call) or not (parent.func is node or node in parent.args):
                        found.append((where, target, 'not_called', None))
                    else:
                        keyword = next((kw for kw in parent.keywords if kw.arg == 'source'), None)
                        found.append((where, target, keyword.value if keyword else None, scopes[-1]))
            if isinstance(node, _FUNCTIONS):
                child_active = active or node in bound_scopes
                if not child_active and not _has_triggers_text(node, lines):
                    return
                scopes.append(node)
                for child in ast.iter_child_nodes(node):
                    scan(child, node, child_active)
                scopes.pop()
            else:
                for child in ast.iter_child_nodes(node):
                    scan(child, node, active)

        scan(tree, None, None in bound_scopes)
    return found


def test_every_production_wake_names_a_closed_source():
    # A syntax tree holds no reference cycles, so collecting while it is built only re-walks every imported module.
    gc.disable()
    try:
        sites = _call_sites()
    finally:
        gc.enable()
    # The scan must find the real call sites, or it passes vacuously.
    assert len(sites) >= 35, sites
    used = set()
    bad = []
    for where, target, value, function in sites:
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            if value.value in wake_attribution.WAKE_SOURCES:
                used.add(value.value)
                continue
            bad.append((where, target, value.value))
            continue
        # triggers.py forwards its own required ``source`` parameter (changed -> enqueue_pending -> enqueue).
        forwards = (
            where.startswith('utils/conversations/v3/triggers.py:')
            and isinstance(value, ast.Name)
            and value.id == 'source'
            and function is not None
            and 'source' in {arg.arg for arg in function.args.kwonlyargs}
        )
        if not forwards:
            bad.append((where, target, ast.dump(value) if isinstance(value, ast.AST) else value))
    assert not bad, bad
    assert 'unknown' not in wake_attribution.WAKE_SOURCES
    # Sources set inside triggers.py by literal: batch_commit, native_ready, finish_landed (and late_follow_up and
    # budget_continuation through wake_attribution.wake). Every other enum value has a production caller.
    unused = wake_attribution.WAKE_SOURCES - used
    assert unused <= {'late_follow_up', 'budget_continuation'}, unused


def test_every_production_result_is_a_closed_result():
    """Every ``wake_attribution.wake(source, result)`` names results from ``WAKE_RESULTS`` (a literal, or a
    conditional between literals). The presence decision of a late follow-up is a separate counter."""
    path = BACKEND / 'utils' / 'conversations' / 'v3' / 'triggers.py'
    tree = ast.parse(path.read_text())
    found = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == 'wake'
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == 'wake_attribution'
        ):
            source, result = node.args
            pending = [result]
            while pending:
                value = pending.pop()
                if isinstance(value, ast.IfExp):
                    pending.extend((value.body, value.orelse))
                    continue
                assert isinstance(value, ast.Constant), ast.dump(value)
                assert value.value in wake_attribution.WAKE_RESULTS, value.value
                found.append((ast.unparse(source), value.value))
    assert ('source', 'created') in found and ("'late_follow_up'", 'deduped') in found
    assert wake_attribution.WAKE_RESULTS == ('created', 'deduped', 'error', 'skipped', 'coalesced')


def test_source_is_required():
    calls = [
        lambda: triggers.enqueue('u'),
        lambda: triggers.changed('u', 'c'),
        lambda: triggers.enqueue_pending('u'),
        lambda: triggers.enqueue_summary('u', {'id': 'c'}),
    ]
    for call in calls:
        with pytest.raises(TypeError, match='source'):
            call()


# ---- counting create attempts ---------------------------------------------------------------------


class Queue:
    def __init__(self, fail=False):
        self.names = set()
        self.fail = fail
        self.created = []
        self.payloads = {}

    def enqueue(self, queue, url, task_id, payload, *, schedule_at=None, **_):
        if self.fail:
            raise RuntimeError('tasks down')
        if task_id in self.names:
            return False
        self.names.add(task_id)
        self.created.append(task_id)
        self.payloads[task_id] = payload
        return True


@pytest.fixture
def tasks(monkeypatch):
    fake = Queue()
    monkeypatch.setattr(triggers, 'enqueue_named_task', fake.enqueue)
    monkeypatch.setattr(triggers, 'task_base', lambda: 'https://tasks.test')
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    monkeypatch.delenv('REDIS_DB_HOST', raising=False)  # the presence read never leaves the process

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW

    monkeypatch.setattr(triggers, 'datetime', Clock)
    return fake


def wakes(source, result):
    return wake_attribution.WAKES.labels(source, result)._value.get()


def delta(before):
    return {key: wakes(*key) - value for key, value in before.items()}


def snapshot(*sources):
    return {(s, r): wakes(s, r) for s in sources for r in wake_attribution.WAKE_RESULTS}


def test_each_create_attempt_is_counted_once(tasks):
    before = snapshot('speech_write', 'self_tail', 'late_follow_up')
    triggers.enqueue('u', source='speech_write')
    triggers.enqueue('u', source='speech_write')  # same minute: refused as a duplicate
    triggers.enqueue('u', source='self_tail', at=NOW + timedelta(minutes=1))
    moved = delta(before)
    assert moved[('speech_write', 'created')] == 1
    assert moved[('speech_write', 'deduped')] == 1
    assert moved[('self_tail', 'created')] == 1
    assert sum(moved.values()) == 3  # no follow-up while instant_live_text is off


def test_a_failed_create_is_counted_and_still_raises(tasks):
    tasks.fail = True
    before = snapshot('self_race')
    with pytest.raises(RuntimeError):
        triggers.enqueue('u', source='self_race', at=NOW)
    assert delta(before)[('self_race', 'error')] == 1


def test_wrappers_do_not_double_count(tasks, monkeypatch):
    monkeypatch.setattr(triggers.store, 'mark_pending', lambda uid, cid, manual_end=False: True)
    before = snapshot('playback_rebuild', 'manual_end')
    triggers.changed('u', 'c', source='playback_rebuild', wake_key='sync-playback:c')
    triggers.changed('u', 'c', source='manual_end', manual_end=True)
    moved = delta(before)
    assert moved[('playback_rebuild', 'created')] == 1
    assert moved[('manual_end', 'created')] == 1
    assert sum(moved.values()) == 2


def test_pending_wrapper_swallows_but_counts_an_error(tasks):
    tasks.fail = True
    before = snapshot('manual_end')
    triggers.enqueue_pending('u', source='manual_end', manual_end_id='rec')  # never raises, as on main
    assert delta(before) == {**{key: 0 for key in before}, ('manual_end', 'error'): 1}


def test_late_follow_up_is_its_own_attempt(tasks, monkeypatch):
    monkeypatch.setenv(reliability_experiments.ENV, 'instant_live_text')
    before = snapshot('speech_write', 'late_follow_up')
    triggers.enqueue('u', source='speech_write')  # created: no follow-up
    triggers.enqueue('u', source='speech_write')  # refused: one follow-up task created
    triggers.enqueue('u', source='speech_write')  # refused: the follow-up name is refused too
    moved = delta(before)
    assert moved[('speech_write', 'created')] == 1
    assert moved[('speech_write', 'deduped')] == 2
    assert moved[('late_follow_up', 'created')] == 1
    assert moved[('late_follow_up', 'deduped')] == 1
    assert len(tasks.created) == 2


def test_late_follow_up_presence_is_counted_apart_from_its_create_attempt(tasks, monkeypatch):
    monkeypatch.setenv(reliability_experiments.ENV, 'instant_live_text')
    monkeypatch.setattr(triggers, 'owner_presence', lambda uid: 'hidden')
    decisions = {d: wake_attribution.LATE_FOLLOW_UP_PRESENCE.labels(d)._value.get() for d in ('would_skip', 'skipped')}
    before = snapshot('speech_write', 'late_follow_up')
    triggers.enqueue('u', source='speech_write')
    triggers.enqueue('u', source='speech_write')  # refused: measured, and still followed up (suppression off)
    moved = delta(before)
    assert moved[('late_follow_up', 'created')] == 1 and sum(moved.values()) == 3
    assert wake_attribution.LATE_FOLLOW_UP_PRESENCE.labels('would_skip')._value.get() - decisions['would_skip'] == 1
    assert wake_attribution.LATE_FOLLOW_UP_PRESENCE.labels('skipped')._value.get() == decisions['skipped']


def test_an_unlisted_presence_decision_is_bounded():
    before = wake_attribution.LATE_FOLLOW_UP_PRESENCE.labels('invalid')._value.get()
    wake_attribution.presence('not-a-decision')
    assert wake_attribution.LATE_FOLLOW_UP_PRESENCE.labels('invalid')._value.get() - before == 1


def test_summary_stage_attempts_are_counted(tasks):
    before = snapshot('summary_handoff')
    row = {'id': 'c', 'sync_content_revision': 1}
    assert triggers.enqueue_summary('u', row, source='summary_handoff') is True
    assert triggers.enqueue_summary('u', row, source='summary_handoff') is False
    moved = delta(before)
    assert moved[('summary_handoff', 'created')] == 1
    assert moved[('summary_handoff', 'deduped')] == 1


def test_an_unlisted_source_is_bounded():
    before = wakes('invalid', 'created')
    wake_attribution.wake('uid-123-dynamic', 'created')
    assert wakes('invalid', 'created') == before + 1


# ---- task-name classes ----------------------------------------------------------------------------


def test_every_name_triggers_creates_has_its_class(tasks, monkeypatch):
    monkeypatch.setenv(reliability_experiments.ENV, 'instant_live_text')
    monkeypatch.setattr(triggers, 'settle_older_enabled', lambda uid: True)
    later = NOW + timedelta(minutes=3)
    cases = [
        (dict(source='speech_write'), 'minute'),
        (dict(source='speech_write'), 'late'),  # the refused write's follow-up
        (dict(source='manual_end', manual_end_id='rec'), 'end'),
        (dict(source='native_ready', native_manual_ready=('rec', 3)), 'native'),
        (dict(source='native_ready', native_manual_ready=('rec', 3), native_rearm=True), 'native'),
        (dict(source='self_settle', at=later, settlement=True), 'settle'),
        (dict(source='self_unvisited', at=later, wake_key='token'), 'wake'),
        (dict(source='finish_landed', finish_wake=('cut', NOW)), 'finish'),
    ]
    for kwargs, _ in cases:
        triggers.enqueue('u', **kwargs)
    triggers.enqueue_summary('u', {'id': 'c'}, source='summary_handoff')
    triggers.enqueue_continuation('u', {'uid': 'u'}, queue_name=triggers.queue(), task_name=MINUTE_NAME, retry=0)
    expected = [expected for _, expected in cases] + ['stage', 'continue']
    classes = [wake_attribution.name_class(name) for name in tasks.created]
    assert classes == expected
    resource_classes = [
        wake_attribution.name_class(f'projects/p/locations/us-central1/queues/q/tasks/{name}') for name in tasks.created
    ]
    assert resource_classes == expected


@pytest.mark.parametrize(
    'name',
    [
        None,
        '',
        '12345678901234567890',
        'conversations-v3-sweep',
        'conversations-v3-abc-1',
        'bogus/prefix/conversations-v3-0123456789abcdef0123456789abcdef-12345',
        'x' * 600,
    ],
)
def test_missing_or_unrecognized_names_are_unknown(name):
    assert wake_attribution.name_class(name) == 'unknown'


# ---- lease bookkeeping versus work ----------------------------------------------------------------


def doc(path):
    return Write(update={'name': f'projects/p/databases/(default)/documents/{path}'})


LEASE = 'users/u/conversation_v3_leases/builder'
ROW = 'users/u/conversations/c'


@pytest.fixture
def probe_on(monkeypatch):
    monkeypatch.setattr(probe, 'probe_enabled', lambda: True)
    monkeypatch.setattr(probe, 'probe_installed', lambda: True)


def commit(*paths, lease=False):
    if lease:
        with probe.lease_bookkeeping(leases.LEASE_COLLECTION):
            probe._after([doc(path) for path in paths], None, False)
    else:
        probe._after([doc(path) for path in paths], None, False)


@pytest.mark.parametrize(
    'commits, expected',
    [
        ([], '0'),
        # Claim and release: the 2-write chain that is only bookkeeping.
        ([((LEASE,), True), ((LEASE,), True)], 'lease_only'),
        # Claim, renewal, release across a re-pass: still only bookkeeping at 3 writes.
        ([((LEASE,), True), ((LEASE,), True), ((LEASE,), True)], 'lease_only'),
        # Claim and one row write, no release: also 2 billed writes, but work.
        ([((LEASE,), True), ((ROW,), False)], 'work'),
        # The store writes backoff or cursors to the same lease document outside the lease module: work.
        ([((LEASE,), True), ((LEASE,), False)], 'work'),
        # A claim that refunds a preempted attempt in the same transaction: the row write is work.
        ([((LEASE, ROW), True)], 'work'),
    ],
)
def test_lease_only_is_exact(probe_on, commits, expected):
    with probe.count_delivery_writes() as tally:
        for paths, lease in commits:
            commit(*paths, lease=lease)
    assert wake_attribution.writes_class(tally) == expected


def test_suspended_stage_writes_still_count_for_the_delivery(probe_on):
    with probe.count_delivery_writes() as tally, probe.count_committed_writes() as chain:
        commit(LEASE, lease=True)
        with probe.suspend_committed_write_count():
            commit(ROW)  # a summary drained after the chain
        commit(LEASE, lease=True)
    assert chain.total == 2  # the existing billed-writes histogram is unchanged
    assert wake_attribution.writes_class(tally) == 'work'


def test_probe_off_is_unknown(monkeypatch):
    monkeypatch.setattr(probe, 'probe_enabled', lambda: False)
    with probe.count_delivery_writes() as tally:
        commit(ROW)
    assert tally is None
    assert wake_attribution.writes_class(tally) == 'unknown'


@pytest.mark.asyncio
async def test_the_delivery_tally_reaches_executor_threads(probe_on):
    with probe.count_delivery_writes() as tally:
        await run_blocking(db_executor, commit, LEASE, lease=True)
        await run_blocking(db_executor, commit, ROW)
    assert (tally.total, tally.lease) == (2, 1)


@pytest.mark.parametrize('name', ['acquire', 'acquire_observed', 'release', 'renew', 'mark_llm_preemptible'])
def test_lease_module_marks_its_transactions_as_bookkeeping(monkeypatch, name):
    seen = []

    def run(client, fn):
        seen.append(probe._lease_bookkeeping.get())
        return (None, {}, None) if name == 'acquire_observed' else None

    monkeypatch.setattr(leases, 'run_preloaded_transaction_with_contention_retry', run)
    client = type('Client', (), {'collection': lambda self, *_: self, 'document': lambda self, *_: self})()
    args = {
        'acquire': ('u', 'builder'),
        'acquire_observed': ('u', 'builder'),
        'release': ('u', 'builder', 'token'),
        'renew': ('u', 'builder', 'token'),
        'mark_llm_preemptible': ('u', 'builder', 'token', True),
    }[name]
    getattr(leases, name)(*args, firestore_client=client)
    assert seen == ['conversation_v3_leases']
    assert probe._lease_bookkeeping.get() is None


# ---- the route counts each delivery ---------------------------------------------------------------


def deliveries(name_class, outcome, writes):
    return wake_attribution.DELIVERIES.labels(name_class, outcome, writes, 'unknown')._value.get()


def task_request(name):
    headers = [(b'x-cloudtasks-taskname', name.encode())] if name else []
    return Request({'type': 'http', 'headers': headers})


MINUTE_NAME = f'conversations-v3-{hashlib.sha256(b"u").hexdigest()[:32]}-{int(NOW.timestamp()) // 60}'


@pytest.mark.asyncio
async def test_route_counts_a_lease_only_delivery(monkeypatch, probe_on):
    async def idle(uid, *, background):
        await run_blocking(db_executor, commit, LEASE, lease=True)
        await run_blocking(db_executor, commit, LEASE, lease=True)
        return 'committed'

    monkeypatch.setattr(service, 'reconcile', idle)
    before = deliveries('minute', 'committed', 'lease_only')
    response = await route.reconcile(route.ReconcileRequest(uid='u'), task_request(MINUTE_NAME), _retry=0)
    assert response == {'outcome': 'committed'}
    assert deliveries('minute', 'committed', 'lease_only') == before + 1


@pytest.mark.asyncio
async def test_route_counts_outline_open_separately_from_builder_wakes(monkeypatch, probe_on, tasks):
    async def busy(uid, **kwargs):
        return 'busy'

    monkeypatch.setattr(service, 'reconcile', busy)
    triggers.enqueue('u', source='outline_open', outline_open_id='c')
    triggers.enqueue('u', source='self_race', wake_key='race')
    outline_name, wake_name = tasks.created
    assert wake_attribution.name_class(outline_name) == wake_attribution.name_class(wake_name) == 'wake'
    before_outline = deliveries('outline_open', 'busy', '0')
    before_wake = deliveries('wake', 'busy', '0')

    outline = await route.reconcile(
        route.ReconcileRequest(uid='u', stage='outline_open', cid='c'), task_request(outline_name), _retry=0
    )
    assert outline.status_code == 409
    ordinary = await route.reconcile(route.ReconcileRequest(uid='u'), task_request(wake_name), _retry=0)
    assert ordinary == {'outcome': 'busy'}
    assert deliveries('outline_open', 'busy', '0') == before_outline + 1
    assert deliveries('wake', 'busy', '0') == before_wake + 1


@pytest.mark.asyncio
async def test_route_counts_busy_and_errors_without_changing_the_answer(monkeypatch, probe_on):
    async def busy(uid, *, background):
        return 'busy'

    monkeypatch.setattr(service, 'reconcile', busy)
    before = deliveries('unknown', 'busy', '0')
    response = await route.reconcile(route.ReconcileRequest(uid='u'), task_request(None), _retry=0)
    assert response == {'outcome': 'busy'}  # a background wake answers busy as on main
    assert deliveries('unknown', 'busy', '0') == before + 1

    async def boom(uid, *, background):
        await run_blocking(db_executor, commit, ROW)
        raise ValueError('bug')

    monkeypatch.setattr(service, 'reconcile', boom)
    before = deliveries('minute', 'error', 'work')
    with pytest.raises(ValueError):
        await route.reconcile(route.ReconcileRequest(uid='u'), task_request(MINUTE_NAME), _retry=0)
    assert deliveries('minute', 'error', 'work') == before + 1


# ---- the series reach the scrape -----------------------------------------------------------------


def _keep_rules(node):
    if isinstance(node, dict):
        if node.get('action') == 'keep' and isinstance(node.get('regex'), str):
            yield node['regex']
        for value in node.values():
            yield from _keep_rules(value)
    elif isinstance(node, list):
        for value in node:
            yield from _keep_rules(value)


@pytest.mark.parametrize(
    'metric',
    [
        'omi_conversations_v3_wakes_total',
        'omi_conversations_v3_deliveries_total',
        'omi_conversations_v3_late_follow_up_presence_total',
    ],
)
@pytest.mark.parametrize(
    'profile', ['cloud_run_gmp_sync.yaml', 'cloud_run_gmp_backend_sync.yaml', 'cloud_run_gmp_sidecar.yaml']
)
def test_the_counters_are_registered_and_survive_the_scrape_allow_lists(metric, profile):
    from prometheus_client import REGISTRY, generate_latest

    wake_attribution.wake('sweep', 'created')
    wake_attribution.delivered(None, 'committed', None)
    wake_attribution.presence('no_entry')
    assert metric in generate_latest(REGISTRY).decode()
    documents = list(yaml.safe_load_all((BACKEND / 'deploy' / profile).read_text()))
    rules = [rule for document in documents for rule in _keep_rules(document) if 'omi_' in rule]
    assert any(re.fullmatch(rule, metric) for rule in rules)


@pytest.mark.asyncio
@pytest.mark.parametrize('cid,cohort', [('r', 'on'), ('a', 'passes')])
async def test_write_and_slot_share_original_clock_and_bucket_even_after_rollback(tasks, monkeypatch, cid, cohort):
    monkeypatch.setenv('CONVERSATIONS_V3_WAKE_COALESCE', 'passes')
    monkeypatch.setenv('CONVERSATIONS_V3_WAKE_COALESCE_ON_PERCENT', '10')
    monkeypatch.setenv(reliability_experiments.ENV, 'instant_live_text')
    monkeypatch.setattr(triggers.store, 'mark_pending', lambda *args, **kwargs: True)
    monkeypatch.setattr(triggers, 'late_follow_up_presence_read_enabled', lambda: False)
    monkeypatch.setattr(triggers.time, 'time_ns', lambda: 100_000_000_000)
    triggers.changed('u', cid, source='speech_write')
    triggers.changed('u', cid, source='speech_write')
    first, late = tasks.created
    for name in (first, late):
        assert tasks.payloads[name]['c1_cohort'] == cohort
        assert tasks.payloads[name]['c1_wake_ms'] == 100_000
        assert 'cid' not in tasks.payloads[name]

    async def busy(uid, *, background):
        return 'busy'

    monkeypatch.setenv('CONVERSATIONS_V3_WAKE_COALESCE_ON_PERCENT', '0')
    monkeypatch.setattr(service, 'reconcile', busy)
    monkeypatch.setattr(wake_attribution.time, 'time_ns', lambda: 112_500_000_000)
    child = wake_attribution.C1_WAKE.labels(cohort)
    before = child._sum.get()
    body = route.ReconcileRequest(**tasks.payloads[late])
    assert await route.reconcile(body, task_request(late), _retry=0) == {'outcome': 'busy'}
    assert child._sum.get() - before == 12.5
    assert any(
        sample.name.endswith('_total')
        and sample.labels['c1_cohort'] == cohort
        and sample.labels['name_class'] == 'late'
        and sample.labels['outcome'] == 'busy'
        and sample.value > 0
        for sample in wake_attribution.DELIVERIES.collect()[0].samples
    )


@pytest.mark.parametrize('kind', ['settle', 'backoff'])
def test_first_locks_match_sources_once_and_use_actual_delivery_class(monkeypatch, kind):
    monkeypatch.setenv('CONVERSATIONS_V3_WAKE_COALESCE', 'passes')
    monkeypatch.setenv('CONVERSATIONS_V3_WAKE_COALESCE_ON_PERCENT', '10')
    locked = dict(status='completed', finished_at=NOW)
    rows = [
        dict(locked, id='a', v3_recording_ids=['r']),
        dict(locked, id='r', v3_recording_ids=['a']),
        dict(locked, id='mixed', v3_recording_ids=['a', 'r']),
        dict(locked, id='old', v3_recording_ids=['r']),
        dict(locked, id='backfill', v3_recording_ids=['a'], backfilled=True),
        dict(locked, id='open', v3_recording_ids=['r'], v3_unlocked=True),
    ]
    counts = [wake_attribution.C1_CONVERSATIONS.labels(c)._value for c in ('on', 'passes')]
    delays = [wake_attribution.C1_FINISH.labels(c, kind)._sum for c in ('on', 'passes')]
    before = [v.get() for v in counts + delays]
    with wake_attribution.delivery(f'conversations-v3-{"a"*32}-{kind}-123', None, None):
        service._observe_first_locks(rows, {'a': {'status': 'in_progress'}, 'old': locked}, NOW + timedelta(seconds=42))
        service._observe_first_locks(rows, {r['id']: r for r in rows}, NOW + timedelta(seconds=100))
    assert [v.get() - start for v, start in zip(counts + delays, before)] == [1, 1, 42, 42]
    assert wake_attribution._finish_wake.get() is None


@pytest.mark.parametrize('kind', ['settle', 'backoff'])
@pytest.mark.parametrize('delay', [0, 17.25, -1])
def test_finish_delay_uses_scheduled_second_even_for_old_speech(tasks, monkeypatch, kind, delay):
    monkeypatch.setattr(triggers, 'settle_older_enabled', lambda uid: True)
    monkeypatch.setenv('CONVERSATIONS_V3_WAKE_COALESCE', 'passes')
    monkeypatch.setenv('CONVERSATIONS_V3_WAKE_COALESCE_ON_PERCENT', '10')
    options = {'settlement': True} if kind == 'settle' else {'continuation': 'backoff'}
    triggers.enqueue('u', source=f'self_{kind}', at=NOW - timedelta(milliseconds=250), **options)
    name = tasks.created[0]
    assert name.endswith(f'-{kind}-{int(NOW.timestamp())}')
    if kind == 'backoff':
        name = f'projects/p/locations/l/queues/q/tasks/{name}'

    def snapshot_finish(cohort):
        events = wake_attribution.C1_FINISH_EVENTS
        return [
            events.labels(cohort, kind, 'eligible')._value.get(),
            events.labels(cohort, kind, 'delayed')._value.get(),
            events.labels(cohort, kind, 'unmeasured')._value.get(),
            wake_attribution.C1_FINISH_DELAY.labels(cohort, kind)._value.get(),
        ]

    row = dict(id='window', status='completed', finished_at=NOW - timedelta(days=4), v3_recording_ids=['r'])
    before, control = snapshot_finish('on'), snapshot_finish('passes')
    with wake_attribution.delivery(name, None, None):
        service._observe_first_locks([row], {}, NOW + timedelta(seconds=delay))
        service._observe_first_locks([row], {'window': row}, NOW + timedelta(minutes=1))
    assert snapshot_finish('passes') == control
    assert [v - start for v, start in zip(snapshot_finish('on'), before)] == [
        1,
        int(delay > 0),
        int(delay < 0),
        max(0, delay),
    ]


def test_backend_sync_scrapes_guard_inputs():
    docs = yaml.safe_load_all((BACKEND / 'deploy/cloud_run_gmp_backend_sync.yaml').read_text())
    rules = [rule for doc in docs for rule in _keep_rules(doc)]
    for counter in (
        wake_attribution.C1_CONVERSATIONS,
        wake_attribution.C1_FINISH_EVENTS,
        wake_attribution.C1_FINISH_DELAY,
    ):
        assert any(re.fullmatch(rule, counter._name + '_total') for rule in rules), counter._name
    for metric in (wake_attribution.C1_WAKE, wake_attribution.C1_FINISH):
        for suffix in ('_bucket', '_count', '_sum'):
            assert any(re.fullmatch(rule, metric._name + suffix) for rule in rules), metric._name + suffix
