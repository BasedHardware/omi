"""Records Python's Home negotiation (routers/conversations.py read_page) for homemode's Go test.

The real route runs with its four per-owner answers stubbed and both page readers replaced by
recorders, so the output is what read_page decided: which reader ran, with which offset, cursor
and cutoff, the show_held it passed, the X-Omi-Home-Page-Mode echo, and which answers it asked
for. Synthetic owner only. Regenerate from backend/ (pytest needs backend/tests/unit/conftest.py):

    cp ../backend-go/internal/adapters/conversationviews/readmodel/homemode/testdata/oracle_test.py \
       tests/unit/test_zz_homemode_oracle.py
    HOMEMODE_ORACLE_OUT=$PWD/../backend-go/internal/adapters/conversationviews/readmodel/homemode/testdata/oracle.json \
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
    with open(os.environ['HOMEMODE_ORACLE_OUT'], 'w', encoding='utf-8') as handle:
        json.dump(out, handle, indent=1, sort_keys=True)
        handle.write('\n')
