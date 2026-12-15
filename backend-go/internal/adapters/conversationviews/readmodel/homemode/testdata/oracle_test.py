"""Records Python's Home negotiation (routers/conversations.py read_page) for homemode's Go test.

test_record_homemode_oracle: the real route runs with its four per-owner answers stubbed and both page readers replaced by
recorders, so the output is what read_page decided: which reader ran, with which offset, cursor
and cutoff, the show_held it passed, the X-Omi-Home-Page-Mode echo, and which answers it asked
for. test_record_homemode_config: the real conversations_v3_enabled, v3_intake_held_out,
home_visibility_index.enabled and writer_fence under environment, marker and membership
combinations (oracle_config.json). Synthetic owner only. Regenerate from backend/ (pytest needs backend/tests/unit/conftest.py):

    cp ../backend-go/internal/adapters/conversationviews/readmodel/homemode/testdata/oracle_test.py \
       tests/unit/test_zz_homemode_oracle.py
    HOMEMODE_ORACLE_DIR=$PWD/../backend-go/internal/adapters/conversationviews/readmodel/homemode/testdata \
       .venv/bin/python -m pytest -q tests/unit/test_zz_homemode_oracle.py
    rm tests/unit/test_zz_homemode_oracle.py
"""

from datetime import datetime, timezone
import itertools
import json
import os

from fastapi import Request, Response

CUTOFF = datetime(2026, 12, 3, 4, 5, 6, 789000, tzinfo=timezone.utc)
HEADERS = [None, 'auto', 'indexed', 'legacy', 'Auto']
CONTINUATIONS = {
    'first': {},
    'cursor': {'cursor': 'tok'},
    'offset': {'offset': 50},
    'both': {'offset': 50, 'cursor': 'tok'},
}
FILTERS = {
    'home': {},
    'statuses-empty': {'statuses': ''},
    'capture': {'statuses': 'in_progress'},
    'spaced': {'statuses': 'processing, completed'},
    'discarded': {'include_discarded': True},
    'sources': {'sources': 'omi'},
    'sources-comma': {'sources': ','},
    'sources-space': {'sources': ' '},
    'folder': {'folder_id': 'f1'},
    'folder-empty': {'folder_id': ''},
    'starred': {'starred': False},
    'dated': {'start_date': datetime(2026, 12, 1, tzinfo=timezone.utc)},
}


def cases():
    # The full negotiation matrix on the default Home, then each filter once per header.
    for header, (cont, extra), v3, held, indexed, cutoff in itertools.product(
        HEADERS, CONTINUATIONS.items(), [True, False], [False, True], [True, False], ['stored', 'none']
    ):
        yield dict(header=header, continuation=cont, filter='home', params=extra, v3=v3, held=held,
                   indexed=indexed, cutoff=cutoff)
    for (name, extra), header in itertools.product(list(FILTERS.items())[1:], ['auto', None]):
        yield dict(header=header, continuation='first', filter=name, params=extra, v3=True, held=False,
                   indexed=True, cutoff='stored')


def run(routes, case, monkeypatch):
    from database import home_visibility_index

    asked = []

    def answer(name, value):
        def fn(uid, **kwargs):
            asked.append(name)
            return value

        return fn

    monkeypatch.setattr(routes, 'conversations_v3_enabled', answer('v3', case['v3']))
    monkeypatch.setattr(routes, 'v3_intake_held_out', answer('held', case['held']))
    monkeypatch.setattr(home_visibility_index, 'enabled', answer('indexed', case['indexed']))
    monkeypatch.setattr(home_visibility_index, 'audit_enabled', lambda uid: False)
    monkeypatch.setattr(
        home_visibility_index, 'cutoff', answer('cutoff', CUTOFF if case['cutoff'] == 'stored' else None)
    )
    read = {}

    def legacy(uid, limit, offset, *, cursor=None, cursor_page=None, show_held=False, **kwargs):
        read.update(reader='legacy', offset=offset, cursor=cursor, show_held=show_held)
        cursor_page.update(storage_rows=0, has_more=False)
        return []

    def hybrid(uid, *, limit, cutoff_at, cursor=None, cursor_page=None, show_held=False, **kwargs):
        read.update(reader='indexed', offset=None, cursor=cursor, show_held=show_held,
                    cutoff=cutoff_at.isoformat())
        cursor_page.update(storage_rows=0, has_more=False)
        return []

    monkeypatch.setattr(routes.conversations_db, 'get_conversations_without_photos', legacy)
    monkeypatch.setattr(routes.conversations_db, 'get_home_hybrid_conversations', hybrid)
    headers = [] if case['header'] is None else [(b'x-omi-home-page-mode', case['header'].encode())]
    response = Response()
    params = dict(
        request=Request({'type': 'http', 'query_string': b'', 'headers': headers}),
        response=response, uid='owner-1', limit=50, offset=0, statuses='processing,completed',
        include_discarded=False, sources=None, start_date=None, end_date=None, folder_id=None,
        starred=None, cursor=None,
    )
    params.update(case['params'])
    routes.get_conversations(**params)
    return dict(read, echo=response.headers.get('X-Omi-Home-Page-Mode'), asked=asked)


def test_record_homemode_oracle(monkeypatch):
    from routers import conversations as routes

    monkeypatch.setattr(routes, '_heal_locked_conversations_if_eligible', lambda *a: None)
    monkeypatch.setattr(routes, 'redact_conversations_for_list', lambda *a: None)
    monkeypatch.setattr(routes, '_pending_audio_served', lambda *a: False)
    out = []
    for case in cases():
        with monkeypatch.context() as patch:
            result = run(routes, case, patch)
        params = {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in case['params'].items()}
        out.append(dict(case, params=params, then=result))
    write('oracle.json', out)


def write(name, rows):
    # One case per line, so a regenerated file diffs by case.
    with open(os.path.join(os.environ['HOMEMODE_ORACLE_DIR'], name), 'w', encoding='utf-8') as handle:
        handle.write('[\n' + ',\n'.join(json.dumps(row, sort_keys=True) for row in rows) + '\n]\n')


ABSENT = '<absent>'
FENCES = [
    '2026-12-02T05:15:00Z', ' 2026-12-02T05:15:00+00:00 ', '2026-12-02 05:15:00Z', '2026-12-02T05:15Z',
    '2026-12-02T05Z', '2026-12-02T06:15:00+01:00', '2026-12-01T21:15:00-08:00', '2026-12-02T05:15:00.000Z',
    '2026-12-02T05:15:00.123456Z', '2026-12-02T05:15:00.1234567Z', '2026-12-02T05:15:00,5Z',
    '2026-12-02T05:15:00.Z', '2026-12-02T05:15:00.12a4Z', '20261202T051500Z', '20261202T0515Z',
    '2026-12-02T05:15:00+0000', '2026-12-02T05:15:00+00', '2026-12-02T05:15:00+05:30:15',
    '2026-12-02T05:15:00+05:30:15.25', '2026-12-02T05:15:00+05:99', '2026-12-02T05:15:00+24:00',
    '2026-12-02T05:15:00+23:59', '2026-12-02T05:15:00+0', '2026-12-02T05:15:00+053',
    '2026-W49-3T05:15:00Z', '2026W493T051500Z', '2026-W49T05:15Z', '2026W49T05:15Z', '2020-W53-1T00:00Z',
    '2026-W53-1T00:00Z', '2026-W00-1T00:00Z', '2026-W49-8T00:00Z', '2026-12-02x05:15:00Z',
    '2026-12-02\u00e905:15:00Z', '2026-12-02T24:00:00Z', '2026-12-02T23:60:00Z', '2026-12-02T23:59:60Z',
    '2026-02-29T00:00Z', '2024-02-29T00:00Z', '0000-01-01T00:00Z', '2026-13-01T00:00Z', '2026-12-0205:15Z',
    '2026-12-02T05:15:00', '2026-12-02', '2026-12-02T', 'yesterday', '', '2026-1202T05:15Z', '2026-12-02T5:15Z',
    '2026-12-02T05:1500Z', '2026-12-02T0515:00Z', '+026-12-02T05:15Z', '2026-12-02T05:15:00 +00:00',
    '2026-12-02t05:15:00z', '2026-12-02T05:15:00-00:00', '2026-12-02T05:15:00Z+01:00',
    '2026-12-02T05:15:00:123Z', '2026-12-02T051500123Z', '2026-12-02T05:15xZ', '2026-12-02T05:15:00.Z',
    '2026-12-02T05:15:00.1234567890Z', '2026-12-02T05:15:00.123x5Z', '2026-12-02T05:15:00x',
    '2026-12-02T05:15:00+05:30x', '2026-12-02T05:15:00+05:30.5', '2026-12-02T05:15:00-05:30',
]


def setenv(patch, env):
    for key, value in env.items():
        if value == ABSENT:
            patch.delenv(key, raising=False)
        else:
            patch.setenv(key, value)


def v3_cases():
    stages = [ABSENT, '', 'beta', ' All ', 'all', 'none']
    env_stages = [ABSENT, '', 'prod', ' PROD ', 'staging']
    markers = [(True, True), (False, True), (True, False)]
    members = [None, {}, {'prod': {'conversations-v3': True}},
               {'local': {'conversations-v3': True, 'conversations-v3-holdout': True}},
               {'prod': {'conversations-v3-holdout': True}}]
    for stage, env_stage, (seen, capable), member in itertools.product(stages, env_stages, markers, members):
        yield dict(env={'CONVERSATIONS_V3_STAGE': stage, 'OMI_ENV_STAGE': env_stage}, seen=seen,
                   capable=capable, members=member)
    for extra in [{'CONVERSATIONS_V3': 'off'}, {'CONVERSATIONS_V3': ' OFF '}, {'CONVERSATIONS_V3': 'false'},
                  {'CONVERSATIONS_V3_HOLDOUT': 'no'}, {'CONVERSATIONS_V3_HOLDOUT': 'maybe'},
                  {'CONVERSATIONS_V3_UID_ALLOWLIST': ' x , owner-1 '}]:
        for member in [None, {}, {'prod': {'conversations-v3-holdout': True, 'conversations-v3': False}}]:
            env = {'CONVERSATIONS_V3_STAGE': 'none', 'OMI_ENV_STAGE': 'prod', **extra}
            yield dict(env=env, seen=True, capable=True, members=member)
            yield dict(env={**env, 'CONVERSATIONS_V3_STAGE': 'all'}, seen=True, capable=True, members=member)


def index_cases():
    base = {'OMI_HOME_VISIBILITY_INDEX_ENABLED': ABSENT, 'OMI_HOME_VISIBILITY_INDEX_OWNERS': ABSENT,
            'OMI_HOME_VISIBILITY_INDEX_PERCENT': ABSENT, 'OMI_HOME_VISIBILITY_INDEX_STAGE': ABSENT}
    for value in [ABSENT, '', '33.3', '33.4', '3_4', '1__0', ' 50 ', 'nan', 'inf', '-inf', '1e2', '0x40', '100',
                  'lots']:
        yield dict(env={**base, 'OMI_HOME_VISIBILITY_INDEX_PERCENT': value}, seen=False)
    for enabled, owners in itertools.product([ABSENT, '', 'false', ' OFF ', 'maybe'], [ABSENT, 'x, owner-1']):
        yield dict(env={**base, 'OMI_HOME_VISIBILITY_INDEX_ENABLED': enabled,
                        'OMI_HOME_VISIBILITY_INDEX_OWNERS': owners}, seen=False)
    for stage, seen in itertools.product([ABSENT, '', 'beta', ' Beta ', 'off'], [True, False]):
        yield dict(env={**base, 'OMI_HOME_VISIBILITY_INDEX_STAGE': stage}, seen=seen)


def test_record_homemode_config(monkeypatch):
    from config import conversations_v3, rollout_cohorts as policy
    from database import home_visibility_index
    from utils import rollout_cohorts as runtime
    from utils.conversations import beta_client_marker
    from utils.conversations.v3 import client_capability

    out = {'fence': [], 'v3': [], 'index': []}
    for raw in FENCES:
        with monkeypatch.context() as patch:
            patch.setenv(home_visibility_index.WRITER_FENCE_ENV, raw)
            value = home_visibility_index.writer_fence()
        out['fence'].append({'raw': raw, 'fence': value and value.astimezone(timezone.utc).isoformat()})
    for case in v3_cases():
        with monkeypatch.context() as patch:
            for key in ('CONVERSATIONS_V3', 'CONVERSATIONS_V3_HOLDOUT', 'CONVERSATIONS_V3_UID_ALLOWLIST'):
                patch.delenv(key, raising=False)
            setenv(patch, case['env'])
            patch.setattr(beta_client_marker, 'client_seen_cached', lambda uid, **kw: case['seen'])
            patch.setattr(client_capability, 'capable_cached', lambda uid, **kw: case['capable'])
            patch.setattr(policy, '_membership_resolver', runtime._in_rollout_cohort)
            patch.setattr(runtime._cache, 'get', lambda uid: case['members'])
            result = dict(v3=conversations_v3.conversations_v3_enabled('owner-1'),
                          held=conversations_v3.v3_intake_held_out('owner-1'))
        out['v3'].append(dict(case, then=result))
    for case in index_cases():
        with monkeypatch.context() as patch:
            setenv(patch, case['env'])
            patch.setattr(beta_client_marker, 'client_seen_cached', lambda uid, **kw: case['seen'])
            result = home_visibility_index.enabled('owner-1')
        out['index'].append(dict(case, then=result))
    with open(os.path.join(os.environ['HOMEMODE_ORACLE_DIR'], 'oracle_config.json'), 'w', encoding='utf-8') as handle:
        handle.write('{\n' + ',\n'.join(
            json.dumps(key) + ': [\n' + ',\n'.join(json.dumps(row, sort_keys=True) for row in rows) + '\n]'
            for key, rows in out.items()) + '\n}\n')
