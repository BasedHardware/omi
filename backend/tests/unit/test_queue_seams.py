"""Every queued piece of work needs a consumer that exists, understands it, and is watched.

Reads the shipped config and source of both sides, so a new producer cannot pass by agreeing with itself.
"""

import ast
import asyncio
from functools import cache
from pathlib import Path
import re
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import urlsplit

import yaml

from config.queue_flow import TASK_QUEUES
from utils import provider_stt_tasks

BACKEND = Path(__file__).resolve().parents[2]
GO_SUMMARY_WRITERS = [
    BACKEND.parent / f'backend-go/internal/adapters/batchfollow/{name}.go' for name in ('outbox', 'session')
]
QUEUE_NAME = re.compile(r'_QUEUE$')
HANDLER_NAME = re.compile(r'_HANDLER_URL$')
# Hosts in the scheduler manifest that this repository's Python routers do not serve.
OTHER_HOSTS = re.compile(r'^([\w-]*run\.googleapis\.com|admin\.omi\.me|desktop-backend[\w.-]*)$')


@cache
def prod_values() -> dict[str, set[str]]:
    """Literal production env values, by name, from every service in the runtime manifest."""
    found: dict[str, set[str]] = {}

    def walk(node):
        if isinstance(node, list):
            for child in node:
                walk(child)
        elif isinstance(node, dict):
            for name, child in node.items():
                if isinstance(child, dict) and isinstance(child.get('value'), str) and child['value']:
                    found.setdefault(str(name), set()).add(child['value'])
                walk(child)

    walk(yaml.safe_load((BACKEND / 'deploy/runtime_env/prod.overlay.yaml').read_text()))
    return found


@cache
def post_routes() -> list[re.Pattern]:
    """Path patterns of every POST route declared in routers/, including the router's prefix."""
    patterns = []
    for path in (BACKEND / 'routers').rglob('*.py'):
        source = path.read_text()
        if '.post(' not in source:
            continue
        tree = ast.parse(source)
        prefixes = {''} | {
            keyword.value.value
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and getattr(node.func, 'id', getattr(node.func, 'attr', '')) == 'APIRouter'
            for keyword in node.keywords
            if keyword.arg == 'prefix' and isinstance(keyword.value, ast.Constant)
        }
        constants = {
            target.id: node.value
            for node in tree.body
            if isinstance(node, ast.Assign)
            for target in node.targets
            if isinstance(target, ast.Name)
        }
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and getattr(node.func, 'attr', '') == 'post' and node.args):
                continue
            declared = constants.get(getattr(node.args[0], 'id', ''), node.args[0])
            if isinstance(declared, ast.Constant) and isinstance(declared.value, str):
                for prefix in prefixes:
                    route = re.sub(r'\\{[^/]+?\\}', '[^/]+', re.escape(prefix + declared.value))
                    patterns.append(re.compile(route + r'\Z'))
    return patterns


def served(url: str) -> bool:
    path = urlsplit(url).path
    return any(pattern.match(path) for pattern in post_routes())


def test_every_production_task_queue_has_a_waiting_alert():
    """config/queue_flow.py generates the growth and no-drain alerts; an unlisted queue can stop silently."""
    queues = {value for name, values in prod_values().items() if QUEUE_NAME.search(name) for value in values}
    assert len(queues) >= 8, 'the production manifest was not read'
    assert not queues - set(TASK_QUEUES), 'add these queues to TASK_QUEUES and regenerate the alerts'


def test_every_production_task_handler_is_a_route():
    urls = {value for name, values in prod_values().items() if HANDLER_NAME.search(name) for value in values}
    # This producer appends its own path to a base URL.
    urls = {url if urlsplit(url).path else url + provider_stt_tasks.ROUTE for url in urls}
    assert len(urls) >= 4, 'the production manifest was not read'
    assert not {url for url in urls if not served(url)}


def test_every_production_scheduler_job_calls_a_route():
    jobs = yaml.safe_load((BACKEND / 'deploy/scheduler/jobs.yaml').read_text())['environments']['prod']['jobs']
    uris = {job['name']: job['target']['uri'] for job in jobs if job['target'].get('type') == 'http'}
    ours = {name: uri for name, uri in uris.items() if not OTHER_HOSTS.match(urlsplit(uri).hostname or '')}
    assert len(ours) >= 10, 'the scheduler manifest was not read'
    assert not {name: uri for name, uri in ours.items() if not served(uri)}


def test_the_enrichment_consumer_accepts_every_kind_that_go_sends(monkeypatch):
    from routers import enrichment

    async def consumed(*_args):
        return 'consumed'

    for consumer in ('_deliver_task', '_save_go_session_audio', '_wake_v3'):
        monkeypatch.setattr(enrichment, consumer, consumed)
    row_task = {'key': 'a' * 64, 'task_token': 'b' * 32}
    fields = {
        'go_session_audio': {'uid': 'owner', 'session': 'bss_' + 'a' * 64},
        'v3_wake': {'uid': 'owner', 'conversation_id': 'conversation'},
    }
    sent = set(re.findall(r'(?:task|audio)Payload\{Kind: "(\w+)"', GO_SUMMARY_WRITERS[1].read_text()))
    assert {'sync_reprocess', 'v3_wake', 'go_session_audio'} <= sent
    for kind in sent:
        payload = {'kind': kind, **fields.get(kind, row_task)}
        request = SimpleNamespace(json=AsyncMock(return_value=payload))
        assert asyncio.run(enrichment._run_enrichment(request, SimpleNamespace())) == 'consumed', kind


def test_every_enrichment_row_writer_sets_what_the_consumer_reads():
    """The consumer and its sweep index these fields without a default, so a row lacking one is never finished."""
    from utils.enrichment import outbox

    source = ast.parse(Path(outbox.__file__).read_text())
    readers = {node.name: node for node in source.body if isinstance(node, ast.FunctionDef)}
    required = {
        node.slice.value
        for name in ('run', 'sweep')
        for node in ast.walk(readers[name])
        if isinstance(node, ast.Subscript)
        and isinstance(node.ctx, ast.Load)
        and isinstance(node.slice, ast.Constant)
        and isinstance(node.slice.value, str)
        and isinstance(node.value, ast.Name)
        and node.value.id in {'row', 'old', 'candidate'}
    } - {
        'wake_check_after',  # the sweep writes it before it reads it
    }
    assert {'uid', 'conversation_id', 'due_at', 'task_token', 'task_due_at', 'version'} <= required

    write = outbox.mark_update(
        'owner',
        'conversation',
        'en',
        current=1000.0,
        settle_at=1120.0,
        coalesce='min',
        effects_only=False,
        batch=False,
        new_dispatch=lambda: {'queue': 'enrichment'},
    )
    row, _ = write(None)
    assert not required - set(row), 'the Python summary writer leaves these unset'

    go_writer = '\n'.join(path.read_text() for path in GO_SUMMARY_WRITERS)
    go_sets = {
        field
        for statement in re.findall(r'^\s*((?:(?:row|patch)\["\w+"\](?:, )?)+) = ', go_writer, re.MULTILINE)
        for field in re.findall(r'\["(\w+)"\]', statement)
    }
    assert not required - go_sets, 'the Go summary writer leaves these unset'
