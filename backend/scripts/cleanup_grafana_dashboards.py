"""Reviewed org 1 cleanup. Prepare and upload a snapshot before either write mode."""

import argparse
import json
import os
from pathlib import Path
from urllib.parse import quote

from provision_page_alarms import GRAFANA_URL, Grafana, check_identity, check_org

INCIDENT = 'omi-incident-drill-down'
FOLDER = 'Incident / Drill-down'
DELETE = {
    'fedizdcosu1oga': 'Deepgram self-hosted',
    'your_custom_uid_X0dfg': 'K8s Node Metrics / Multi Clusters (Node Exporter, Prometheus, Grafana11, 2025, EN)',
    '8709ff88-b089-4e34-9ddb-999a11440fdb': 'Pusher',
    '57c2a5ea-c310-4401-ac72-54dbc6da4c7e': 'Backend API Monitoring',
    '72cfe240-ae8c-4076-845e-c58e28f12d87': 'VAD',
    '303b7396-ce6e-48ee-be24-9c157a710adf': 'Diarizer',
    '07e4c65f-ae79-414d-bf05-99468267d199': 'Parakeet ASR Monitoring',
    '3714dbfa-114b-47a0-99ca-1a26354e792a': 'Omi Kubernetes Events',
    'e736ab7d-d3e8-444f-a743-369b054def9e': 'Plugins',
}
GENERAL = {
    'omi-core-features': 'Omi Core Features',
    'omi-weekly-reliability': 'Weekly Reliability & Hidden Debt',
}
DRILL_DOWN = {
    '5be48038-a72b-4938-99ed-7a8747655294': 'Backend-integration',
    '8bf7bd3f-8dbc-4f86-a532-557bfac0d7ac': 'Backend-sync',
    '0253019b-c68a-4aef-a27d-6bb3408727fb': 'Backend',
    '3e7c5f57-a1be-4175-81e6-1f0c7c28b9dd': 'Backend API Monitoring',
    'omi-batch-stuck-census': 'Pipeline queues',
    '855b2e16-c098-407a-85dc-dc9ce87698a9': 'Backend-listen',
    'c758b698-01a0-4b5c-b58c-e81e4ff33ccd': 'Pusher',
    '5feac510-b391-48fc-9c4b-1b8dde4ab32a': 'Cloud Armor denied requests',
    'd2d782ef-f537-46b8-969d-f73561ec7d07': 'Cloud Run Services - Logs',
    'omi-fleet-telemetry': 'Fleet telemetry',
    '59aa0de7-15c6-413f-acba-b7e99296ad75': 'Global External ALB',
    '42c46538-7de5-4bd5-a948-9713131330c0': 'GPU Capacity & Health',
    'omi-llm-gateway-prod': 'LLM Gateway — Production',
    '6d3d0897-c5a8-4f7b-b034-a3718c52a63b': 'Omi Services Overview',
    'omi-translation-pipeline': 'Omi Translation Pipeline',
    'omi-resilience-fallbacks': 'Resilience / Fallbacks',
    '6df1be4c-0ff4-4688-a371-5f64e0aeb9e1': 'Per-Status-Code Latency',
}
TITLES = DELETE | GENERAL | DRILL_DOWN
DESTINATIONS = dict.fromkeys(GENERAL, '') | dict.fromkeys(DRILL_DOWN, INCIDENT)


def dashboard_path(uid):
    return '/api/dashboards/uid/' + quote(uid, safe='')


def validate(uid, entry):
    board = entry['dashboard']
    if board['uid'] != uid or board['title'] != TITLES[uid]:
        raise ValueError(f'{uid}: unexpected dashboard identity or title')
    if entry['meta']['provisioned'] is not False:
        raise ValueError(f'{uid}: provisioned dashboard')
    if not isinstance(entry['meta']['folderUid'], str):
        raise ValueError(f'{uid}: missing folder UID')


def snapshot(uid, entry):
    board = entry['dashboard']
    if uid in TITLES:
        validate(uid, entry)
    if board['uid'] != uid:
        raise ValueError('search UID mismatch')
    return {
        'dashboard': board,
        'meta': {'folderUid': entry['meta']['folderUid'], 'provisioned': entry['meta']['provisioned']},
    }


def read_unlisted(api, uid):
    """Read a board that search left out. Search hides boards the token cannot read, so only a 404 means absent."""
    try:
        entry = api.request(dashboard_path(uid))
    except ValueError as error:
        if str(error).endswith(': HTTP 404'):
            return None
        raise ValueError(f'{uid}: cannot prove {TITLES[uid]!r} is absent ({error})') from None
    return snapshot(uid, entry)


def capture(api, deleting):
    check_org(api)
    boards = {}
    page = 1
    while True:
        hits = api.request(f'/api/search?type=dash-db&limit=100&page={page}')
        if not isinstance(hits, list):
            raise ValueError('invalid dashboard search')
        if not hits:
            break
        for hit in hits:
            uid = hit['uid']
            if uid in boards:
                raise ValueError('unstable dashboard pagination')
            boards[uid] = snapshot(uid, api.request(dashboard_path(uid)))
        page += 1
    missing = DESTINATIONS.keys() - boards.keys()
    if missing:
        raise ValueError(f'missing move targets: {sorted(missing)}')
    if deleting:
        for uid in DELETE.keys() - boards.keys():
            board = read_unlisted(api, uid)
            if board is not None:
                boards[uid] = board
        rules = json.dumps(api.rules())
        for uid in DELETE.keys() & boards.keys():
            if uid in rules:
                raise ValueError(f'alert rule references {uid}')
            for other, entry in boards.items():
                if other != uid and uid in json.dumps(entry['dashboard']):
                    raise ValueError(f'{other} references {uid}')
    return {uid: boards[uid] for uid in TITLES if uid in boards}


def changes(current, original=None):
    """Return (uid, destination, board). None destination means delete."""
    actions = []
    if original is None:
        for uid in DELETE:
            print('DELETE', uid, TITLES[uid], '' if uid in current else '(absent)')
            if uid in current:
                actions.append((uid, None, None))
        for uid, dest in DESTINATIONS.items():
            old = current[uid]['meta']['folderUid']
            print(
                'MOVE',
                uid,
                TITLES[uid],
                old or 'General',
                '->',
                FOLDER if dest else 'General',
                '(unchanged)' if old == dest else '',
            )
            if old != dest:
                actions.append((uid, dest, current[uid]['dashboard']))
    else:
        if not DESTINATIONS.keys() <= original.keys() <= TITLES.keys():
            raise ValueError('unexpected backup scope')
        for uid, entry in original.items():
            validate(uid, entry)
            dest = entry['meta']['folderUid']
            folder = current[uid]['meta']['folderUid'] if uid in current else None
            if uid not in current:
                board = dict(entry['dashboard'], id=None, version=0)
            elif folder == dest or (uid in DELETE and folder != INCIDENT):
                continue
            elif folder != DESTINATIONS.get(uid, INCIDENT):  # an earlier apply moved some boards now in DELETE
                raise ValueError(f'{uid}: folder changed since apply')
            else:
                # Preserve subsequent dashboard edits and use optimistic version checks.
                board = current[uid]['dashboard']
            print('RESTORE', uid, dest or 'General')
            actions.append((uid, dest, board))
    return actions


def execute(api, actions):
    if any(dest == INCIDENT for _, dest, _ in actions):
        folders = api.request('/api/folders?limit=1000')
        folder = next((f for f in folders if f['uid'] == INCIDENT), None)
        if folder is None:
            folder = api.request('/api/folders', {'uid': INCIDENT, 'title': FOLDER}, 'POST')
        if folder['uid'] != INCIDENT or folder['title'] != FOLDER:
            raise ValueError('unexpected incident folder')
    for uid, dest, board in actions:
        if dest is None:
            api.request(dashboard_path(uid), method='DELETE')
        else:
            api.request('/api/dashboards/db', {'dashboard': board, 'folderUid': dest, 'overwrite': False}, 'POST')
            saved = api.request(dashboard_path(uid))
            validate(uid, saved)
            if saved['meta']['folderUid'] != dest:
                raise ValueError(f'{uid}: folder readback failed')


def run(api, operation, backup, sha, run_id, *, commit=False, source=None):
    check_identity(sha, run_id)
    original = None
    if operation == 'restore':
        path, source_sha, source_id = source
        check_identity(source_sha, source_id)
        snapshot = json.loads(path.read_text())
        if (snapshot['operation'], snapshot['sha'], snapshot['run_id']) != ('apply', source_sha, source_id):
            raise ValueError('wrong cleanup apply backup')
        original = snapshot['boards']
        if not isinstance(original, dict):
            raise ValueError('invalid backup')
    current = capture(api, operation != 'restore')
    actions = changes(current, original)
    if operation == 'plan':
        return
    state = {'operation': operation, 'sha': sha, 'run_id': run_id, 'boards': current}
    if not commit:
        with backup.open('x') as stream:
            json.dump(state, stream)
    elif state != json.loads(backup.read_text()):
        raise ValueError('live dashboards changed after backup')
    else:
        execute(api, actions)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=['plan', 'apply', 'restore'], nargs='?', default='plan')
    parser.add_argument('--commit', action='store_true')
    args = parser.parse_args()
    temp = Path(os.environ['RUNNER_TEMP'])
    filename = 'grafana-dashboard-backup.json'
    run(
        Grafana(GRAFANA_URL, os.environ['MONITOR_GRAFANA_TOKEN']),
        args.operation,
        temp / filename,
        os.environ['GITHUB_SHA'],
        os.environ['GITHUB_RUN_ID'],
        commit=args.commit,
        source=(temp / 'cleanup-restore' / filename, os.getenv('SOURCE_SHA'), os.getenv('SOURCE_RUN_ID')),
    )


if __name__ == '__main__':
    main()
