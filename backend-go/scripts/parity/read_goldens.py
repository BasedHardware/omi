"""Record a small replay from the same synthetic fixtures as the live read sweep."""

import json
import os
from http.client import HTTPConnection
from urllib.parse import urlencode


def fixture():
    stamp = '2099-01-01T12:00:00Z'
    return {
        'import_jobs/other': dict(id='other', uid='parity-other', status='completed', created_at=stamp),
        'import_jobs/first': dict(id='first', status='completed', source_type='limitless', created_at=stamp),
        'import_jobs/second': dict(
            id='second',
            status='cancelled',
            cancellation_pending=True,
            source_type='limitless',
            created_at='2099-01-02T12:00:00Z',
        ),
        **{
            'conversations/'
            + key: dict(
                id=key,
                created_at=stamp,
                started_at=stamp,
                finished_at=stamp,
                structured=dict(title='Fixture', overview='Overview'),
                status='completed',
                source='omi',
                deleted=key == 'deleted',
                is_locked=key == 'locked',
                discarded=key == 'discarded',
            )
            for key in ('one', 'locked', 'discarded', 'deleted')
        },
        'people/person': dict(id='person', name='Fixture', speech_samples=[], created_at=stamp),
        **{
            'action_items/'
            + key: dict(
                id=key,
                description=text,
                completed=key == 'done',
                is_locked=key == 'locked',
                created_at=stamp,
                updated_at=stamp,
                deleted=key == 'deleted',
            )
            for key, text in [
                ('open', 'Milk'),
                ('both', 'Milk bread'),
                ('done', 'Bread'),
                ('locked', 'Milk'),
                ('deleted', 'Milk'),
            ]
        },
    }


def record(out, auth, cases, report):
    from itertools import cycle

    revisions = json.loads((out / 'revisions').read_text())
    validators = cycle(json.loads((out / 'record-auth').read_text()))
    admin = {'/v1/telemetry/client/aggregates?days=' + day + '&channel=all' for day in ('0', '91')}
    targets = [
        *sorted(admin),
        '/v1/conversations',
        '/v1/conversations?limit=1&include_discarded=1',
        '/v1/conversations/one?include_translations=false',
        '/v1/conversations/one?status_poll=1&status_poll=0',
        '/v1/conversations/one?translation_cursor=abc',
        '/v1/conversations/locked',
        '/v1/conversations/deleted',
        '/v1/conversations/discarded?include_discarded=true',
        '/v1/action-items?start_date=0',
        '/v1/screen-activity?date=2026-01-01&app_filter=' + 'a' * 501,
        '/v1/integrations/%E9%9B%AA',
        '/v1/integrations/' + 'a' * 65,
        '/v1/mcp/chat/wait',
        '/v1/telemetry/client/aggregates?days=1&channel=all',
        '/v1/import/jobs',
        '/v1/import/jobs/first',
        '/v1/import/jobs/other',
        '/v2/sync-local-files/absent',
        '/v2/sync-local-files/bp_go_' + 'a' * 64,
        '/v1/conversations/hidden-noise-counts?start_date=2026-01-01&end_date=2026-01-01&tz=' + 'x' * 256,
        '/v1/import/jobs/second',
        '/v1/users/people?include_stats=true',
        '/v1/action-items/search?query=milk+bread',
        '/v1/action-items/search?query=milk+bread&limit=1',
        '/v1/action-items/search?query=the',
        '/v1/conversations?offset=-1&starred=bad&include_discarded=nope',
        '/v1/conversations/absent?status_poll=0',
        '/v1/conversations/absent?status_poll=1&status_poll=1',
        '/v1/conversations/absent?include_translations=false',
        '/v1/conversations/absent?translation_cursor=abc',
    ]
    units = {
        'action-items',
        'conversations',
        'user-content',
        'desktop-prompts',
        'chat-sessions',
        'folders',
        'appscatalog',
        'integrations',
        'workstreams',
        'screen-frames',
        'staged-tasks',
    }
    for result in report['results']:
        case = cases[result['case'] - 1]
        unit = report['routes'][result['route_index']]['unit']
        if unit not in units or result['python']['status'] != 422 or not case['query']:
            continue
        if list(case['headers']) != ['authorization'] or len(str(case['query'])) > 160:
            continue
        targets.append(case['path'] + '?' + urlencode(case['query'], doseq=True))
    conn = HTTPConnection('127.0.0.1', 18080, timeout=10)
    rows = []
    seen = set()
    try:
        for target in dict.fromkeys(targets):
            token = (
                next(validators)
                if target.startswith('/v1/action-items?') and target != '/v1/action-items?start_date=0'
                else auth
            )
            headers = {'Authorization': token}
            if target in admin:
                headers['X-Admin-Key'] = os.environ['ADMIN_KEY']
            conn.request('GET', target, headers=headers)
            response = conn.getresponse()
            if response.status == 500 and target.startswith('/v1/conversations/hidden-noise-counts?'):
                assert response.getheader('Content-Type') == 'text/plain; charset=utf-8'
                rows.append(dict(target=target, status=500, body=response.read().decode(), media='text/plain'))
                conn.close()
                continue
            body = json.loads(response.read())
            if response.status == 429 or response.status >= 500:
                raise RuntimeError(f'unexpected status {response.status} recording {target}')
            if response.status == 422 and isinstance(body['detail'], list):
                key = (target.split('?')[0], tuple((str(i['loc']), i['type']) for i in body['detail']))
                if key in seen:
                    continue
                seen.add(key)
            if target.startswith('/v1/conversations') and response.status == 200:
                for doc in body if isinstance(body, list) else [body]:
                    if doc['updated_at'] != revisions[doc['id']]:
                        raise ValueError('updated_at must be the Firestore revision')
                    doc['updated_at'] = '@revision/' + doc['id']
            row = dict(target=target, status=response.status, body=body)
            if target in admin:
                row['admin'] = True
            if response.getheader('Cache-Control'):
                row['cache'] = response.getheader('Cache-Control')
            if response.getheader('Content-Type').split(';')[0] != 'application/json':
                raise RuntimeError('expected JSON')
            rows.append(row)
    finally:
        conn.close()
    (out / 'reads.json').write_text(json.dumps(dict(docs=fixture(), cases=rows), separators=(',', ':')) + '\n')
