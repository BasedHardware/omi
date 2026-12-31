"""B8 route census: OMI_ROLE role map vs main.py, task/scheduler targets and websockets."""

from __future__ import annotations

import ast
import re
from pathlib import Path
from urllib.parse import urlsplit

import pytest
import yaml

import app_roles
from app_roles import AppRole

BACKEND = Path(__file__).resolve().parents[2]
MAIN = BACKEND / 'main.py'
# Shrink-only: remove an entry when main.py mounts the router.
STUB_ROUTERS_PENDING_MOUNT: frozenset[str] = frozenset()


def _main_include_order() -> list[str]:
    """Routers main.py includes directly, in order (empty once main.py mounts through app_roles)."""

    tree = ast.parse(MAIN.read_text(encoding='utf-8'))
    order: list[str] = []

    def visit(nodes):
        for node in nodes:
            if isinstance(node, ast.If):
                visit(node.body)
                visit(node.orelse)
            elif (
                isinstance(node, ast.Expr)
                and isinstance(node.value, ast.Call)
                and ast.unparse(node.value.func) == 'app.include_router'
            ):
                order.append(ast.unparse(node.value.args[0]))

    visit(tree.body)
    return order


def _main_uses_role_mounts() -> bool:
    return 'mount_routers(' in MAIN.read_text(encoding='utf-8')


def test_all_role_is_exactly_todays_route_table():
    keys = [mount.key for mount in app_roles.ROUTER_MOUNTS]
    assert len(keys) == len(set(keys)), 'a router is mounted twice'
    direct = _main_include_order()
    if _main_uses_role_mounts():
        assert direct == [], 'main.py must mount every router through app_roles, not beside it'
    else:
        assert keys == direct, 'ROUTER_MOUNTS must equal main.py include order (FastAPI matches first route)'


def test_harness_routers_stay_out_of_deployable_route_tables():
    harness = {m.key for m in app_roles.ROUTER_MOUNTS if m.harness_only}
    assert harness == {'chat_first_e2e.router', 'daily_summary_e2e.router'}
    for role in AppRole:
        assert not harness & {m.key for m in app_roles.mounts_for(role)}
    assert harness <= {m.key for m in app_roles.mounts_for(AppRole.ALL, include_harness=True)}


def test_union_of_roles_is_the_all_role():
    union: list[str] = []
    for role in (AppRole.API, AppRole.WORKERS, AppRole.REALTIME):
        union.extend(m.key for m in app_roles.mounts_for(role))
    assert set(union) == {m.key for m in app_roles.mounts_for(AppRole.ALL)}
    for mount in app_roles.ROUTER_MOUNTS:
        assert mount.roles and AppRole.ALL not in mount.roles


def _module_for_path(path: str) -> set[str]:
    owners = set()
    for file in (BACKEND / 'routers').glob('*.py'):
        text = file.read_text(encoding='utf-8')
        if path in text:
            owners.add(file.stem)
            continue
        for prefix in re.findall(r"APIRouter\([^)]*prefix=['\"]([^'\"]+)['\"]", text):
            rest = path[len(prefix) :]
            if path.startswith(prefix) and rest and (f"'{rest}'" in text or f'"{rest}"' in text):
                owners.add(file.stem)
    return owners


def _task_edge_routes() -> set[str]:
    text = (BACKEND / 'scripts/cross_service_contract.py').read_text(encoding='utf-8')
    return set(re.findall(r"route='(/v\d[^']*)'", text))


def _scheduler_backend_paths() -> set[str]:
    jobs = yaml.safe_load((BACKEND / 'deploy/scheduler/jobs.yaml').read_text(encoding='utf-8'))
    paths = set()
    for env in jobs['environments'].values():
        for job in env['jobs']:
            uri = str((job.get('target') or {}).get('uri') or '')
            target = urlsplit(uri)
            host = target.hostname or ''
            if (
                target.scheme == 'https'
                and host.startswith('backend-')
                and host.endswith('.run.app')
                and re.match(r'^/v\d+/', target.path)
            ):
                paths.add(target.path)
    return paths


@pytest.mark.parametrize('path', sorted(_task_edge_routes()))
def test_every_task_and_scheduler_target_is_served_by_workers(path):
    owners = _module_for_path(path)
    assert owners, f'no router defines {path}'
    mounted = {m.module for m in app_roles.ROUTER_MOUNTS}
    if not owners & mounted:
        # Lane 1's stub routers are mounted in main.py only after #22388 reaches integration;
        # contract (a) then mounts them on every role, and the order test forces them into ROUTER_MOUNTS.
        assert owners <= STUB_ROUTERS_PENDING_MOUNT, f'{path} is served by an unmounted router {sorted(owners)}'
        pytest.skip(f'{path}: stub router not mounted yet')
    workers = {m.module for m in app_roles.mounts_for(AppRole.WORKERS)}
    assert owners & workers, f'{path} (in {sorted(owners)}) is not mounted by the workers role'


def test_scheduler_targets_on_backend_services_are_served_by_workers():
    paths = _scheduler_backend_paths()
    assert '/v2/dream-agent/sweep' in paths and '/v2/candidate-integrations/sweep' in paths
    workers = {m.module for m in app_roles.mounts_for(AppRole.WORKERS)}
    for path in paths:
        assert _module_for_path(path) & workers, path


def test_every_websocket_router_is_mounted_by_realtime():
    realtime = {m.module for m in app_roles.mounts_for(AppRole.REALTIME)}
    mounted = {m.module for m in app_roles.ROUTER_MOUNTS}
    for file in (BACKEND / 'routers').glob('*.py'):
        if file.stem in mounted and re.search(r'@router\.websocket\(', file.read_text(encoding='utf-8')):
            assert file.stem in realtime, file.stem


@pytest.mark.parametrize(
    'raw, role',
    [
        (None, AppRole.ALL),
        ('', AppRole.ALL),
        ('all', AppRole.ALL),
        (' Workers ', AppRole.WORKERS),
        ('api', AppRole.API),
    ],
)
def test_role_from_env(raw, role):
    environ = {} if raw is None else {'OMI_ROLE': raw}
    assert app_roles.role_from_env(environ) is role


def test_unknown_role_fails_startup():
    with pytest.raises(app_roles.RoleConfigError, match='OMI_ROLE'):
        app_roles.role_from_env({'OMI_ROLE': 'worker'})


def test_mount_routers_includes_in_role_order():
    class FakeApp:
        def __init__(self):
            self.routers = []

        def include_router(self, router):
            self.routers.append(router)

    app = FakeApp()
    count = app_roles.mount_routers(app, AppRole.WORKERS)
    expected = [getattr(m.router_module, m.attr) for m in app_roles.mounts_for(AppRole.WORKERS)]
    assert count == len(app.routers) and app.routers == expected
    keys = {m.key for m in app_roles.mounts_for(AppRole.WORKERS)}
    assert 'sync.router' in keys and 'transcribe.router' not in keys


def _main_router_imports() -> set[str]:
    """Router modules imported by the route table (app_roles.py, which main.py imports)."""
    tree = ast.parse((BACKEND / 'app_roles.py').read_text(encoding='utf-8'))
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module == 'routers':
            names.update(alias.asname or alias.name for alias in node.names)
    return names


def test_every_imported_router_is_in_the_role_map_and_vice_versa():
    """With main.py mounting through app_roles, an imported router missing from ROUTER_MOUNTS would never serve."""

    if not _main_uses_role_mounts():
        pytest.skip('main.py still includes routers directly')
    mapped = {m.module for m in app_roles.ROUTER_MOUNTS}
    imported = _main_router_imports()
    assert mapped <= imported, f'role map names routers main.py does not import: {sorted(mapped - imported)}'
    assert (
        imported <= mapped | STUB_ROUTERS_PENDING_MOUNT
    ), f'main.py imports routers no role mounts: {sorted(imported - mapped)}'


def test_duplicate_route_checker_still_sees_main_routes():
    """check_duplicate_routes.py must resolve role-map mounts, or it silently passes on an empty main app."""

    import subprocess
    import sys

    result = subprocess.run(
        [sys.executable, str(BACKEND.parent / '.github/scripts/check_duplicate_routes.py')],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout
    # An empty main app would report a handful of combinations; the real table has hundreds.
    match = re.search(r'across (\d+) mounted', result.stdout)
    assert match and int(match.group(1)) > 500, result.stdout


def test_conversation_action_items_delete_has_one_handler():
    """The shadowed bulk delete in routers/action_items.py is gone; conversations' handler serves the path."""
    from routers import action_items, conversations

    def handlers(router):
        return [
            route.endpoint.__name__
            for route in router.routes
            if getattr(route, 'path', None) == '/v1/conversations/{conversation_id}/action-items'
            and 'DELETE' in getattr(route, 'methods', set())
        ]

    assert handlers(action_items.router) == []
    assert handlers(conversations.router) == ['delete_action_item']


def test_graduated_reads_are_absent_from_deployable_roles():
    graduated = {
        '/v1/advice',
        '/v1/announcements/all',
        '/v1/announcements/features',
        '/v1/announcements/general',
        '/v1/announcements/{announcement_id}',
        '/v1/daily-score',
        '/v1/daily-summaries/{summary_id}/shared',
        '/v1/folders/{folder_id}',
        '/v1/goals',
        '/v1/goals/canonical/list',
        '/v1/goals/{goal_id}',
        '/v1/goals/{goal_id}/progress-events',
        '/v1/jit/rollout-decision',
        '/v1/users/me/llm-usage',
        '/v1/users/me/llm-usage/top-features',
        '/v1/users/me/paywall',
        '/v1/users/private-cloud-sync',
        '/v1/users/stats/chat-messages',
        '/v2/chat-sessions/{session_id}',
        '/v2/desktop/appcast.xml',
        '/v2/desktop/download/beta',
        '/v2/desktop/download/latest',
        '/v2/desktop/download/windows',
        '/v2/desktop/previews/{slug}',
        '/v2/desktop/previews/{slug}/{source_sha}',
        '/v2/desktop/releases/{release_id}',
        '/v2/desktop/update-feed/windows',
        '/v2/firmware/latest',
        '/v2/firmware/stable',
        '/v2/firmware/version',
        '/v3/memories/review-queue/{review_id}',
    }
    operations = _deployed_operations()
    assert not graduated.intersection(path for method, path in operations if method == 'GET')
    assert ('POST', '/v1/users/private-cloud-sync') in operations


def test_go_owned_operations_are_absent_and_shared_paths_keep_their_python_methods():
    operations = _deployed_operations()
    retired = {
        ('DELETE', '/v1/dev/keys/{key_id}'),
        ('DELETE', '/v1/mcp/keys/{key_id}'),
        ('GET', '/memory/search'),
        ('GET', '/v1/auth/authorize'),
        ('GET', '/v1/auth/callback/google'),
        ('GET', '/v1/dev/keys'),
        ('GET', '/v1/mcp/keys'),
        ('GET', '/v1/mcp/keys/scopes'),
        ('GET', '/v1/sync/audio/{conversation_id}/urls'),
        ('GET', '/v1/sync/audio/{conversation_id}/{audio_file_id}'),
        ('GET', '/v3/memories'),
        ('GET', '/v3/memories/ledger-history'),
        ('POST', '/v1/auth/callback/apple'),
        ('POST', '/v1/auth/local-dev/custom-token'),
        ('POST', '/v1/auth/token'),
        ('POST', '/v1/dev/keys'),
        ('POST', '/v1/mcp/keys'),
        ('POST', '/v1/sync/audio/{conversation_id}/precache'),
        ('POST', '/v1/users/fcm-token'),
        ('POST', '/v2/capture-receipts/upload'),
        ('POST', '/v2/sync-capture-end'),
        ('POST', '/v2/sync-capture-manifest'),
        ('POST', '/v2/sync-local-files'),
        ('PUT', '/v1/users/time-zone'),
    }
    assert operations.isdisjoint(retired)
    assert {
        ('DELETE', '/v1/users/fcm-token'),
        ('PUT', '/v2/sync-local-files'),
        ('GET', '/v2/sync-local-files/{job_id}'),
        ('POST', '/v2/sync-jobs/run'),
        ('POST', '/v3/memories'),
        ('DELETE', '/v3/memories'),
        ('GET', '/memory/vector/search'),
        ('GET', '/memory/archive/search'),
    } <= operations


def test_legacy_restore_is_served_only_by_apid():
    operations = _deployed_operations()
    assert ('POST', '/v1/action-items/restore-legacy-conversation-items') not in operations
    assert ('POST', '/v1/staged-tasks/migrate') in operations
    assert ('POST', '/v1/staged-tasks/migrate-conversation-items') in operations


def _deployed_operations():
    return {
        (method, route.path)
        for mount in app_roles.mounts_for(AppRole.ALL)
        for route in getattr(mount.router_module, mount.attr).routes
        for method in getattr(route, 'methods', None) or ()
    }


def test_read_and_hosted_mcp_deletion_holds():
    """SCA-10339: release each operation explicitly, independent of the Go traffic percentage."""
    held = {
        ('GET', '/v1/action-items/shared/{token}'),
        ('GET', '/v1/trends'),
        ('GET', '/v1/conversations/{conversation_id}/shared/screenshots'),
        ('GET', '/v1/conversations/{conversation_id}'),
        ('GET', '/.well-known/oauth-authorization-server'),
        ('HEAD', '/.well-known/oauth-authorization-server'),
        ('GET', '/.well-known/oauth-protected-resource'),
        ('HEAD', '/.well-known/oauth-protected-resource'),
        ('GET', '/.well-known/oauth-protected-resource/v1/mcp'),
        ('HEAD', '/.well-known/oauth-protected-resource/v1/mcp'),
        ('GET', '/.well-known/oauth-protected-resource/v1/mcp/sse'),
        ('HEAD', '/.well-known/oauth-protected-resource/v1/mcp/sse'),
        ('GET', '/.well-known/openai-apps-challenge'),
        ('GET', '/authorize'),
        ('POST', '/authorize'),
        ('POST', '/token'),
        ('DELETE', '/v1/mcp'),
        ('GET', '/v1/mcp'),
        ('HEAD', '/v1/mcp'),
        ('POST', '/v1/mcp'),
        ('DELETE', '/v1/mcp/'),
        ('GET', '/v1/mcp/'),
        ('HEAD', '/v1/mcp/'),
        ('POST', '/v1/mcp/'),
        ('GET', '/v1/mcp/action-items'),
        ('POST', '/v1/mcp/action-items'),
        ('GET', '/v1/mcp/action-items/search'),
        ('DELETE', '/v1/mcp/action-items/{action_item_id}'),
        ('PATCH', '/v1/mcp/action-items/{action_item_id}'),
        ('POST', '/v1/mcp/action-items/{action_item_id}/complete'),
        ('GET', '/v1/mcp/chat'),
        ('GET', '/v1/mcp/chat/wait'),
        ('GET', '/v1/mcp/conversations'),
        ('GET', '/v1/mcp/conversations/deleted'),
        ('GET', '/v1/mcp/conversations/search'),
        ('GET', '/v1/mcp/conversations/{conversation_id}'),
        ('GET', '/v1/mcp/daily-summaries'),
        ('GET', '/v1/mcp/goals'),
        ('GET', '/v1/mcp/memories'),
        ('POST', '/v1/mcp/memories'),
        ('GET', '/v1/mcp/memories/search'),
        ('DELETE', '/v1/mcp/memories/{memory_id}'),
        ('PATCH', '/v1/mcp/memories/{memory_id}'),
        ('GET', '/v1/mcp/oauth/grants'),
        ('DELETE', '/v1/mcp/oauth/grants/{grant_id}'),
        ('GET', '/v1/mcp/people'),
        ('POST', '/v1/mcp/people/{person_id}/dismiss'),
        ('PATCH', '/v1/mcp/people/{person_id}/name'),
        ('GET', '/v1/mcp/profile'),
        ('GET', '/v1/mcp/screen-activity'),
        ('DELETE', '/v1/mcp/sse'),
        ('GET', '/v1/mcp/sse'),
        ('HEAD', '/v1/mcp/sse'),
        ('POST', '/v1/mcp/sse'),
        ('GET', '/v1/mcp/sse/info'),
    }
    missing = held - _deployed_operations()
    assert not missing, f'Python deletions awaiting individual clearance on SCA-10339: {sorted(missing)}'
