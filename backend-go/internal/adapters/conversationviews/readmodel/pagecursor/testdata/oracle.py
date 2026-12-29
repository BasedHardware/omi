"""Python oracle for pagecursor (SCA-9191, C5). Synthetic data and a synthetic secret only.

It imports the monorepo's own backend (pass --backend; crosscheck.sh passes this checkout's
backend/, which it first checks is byte-equal to origin/main for both oracle files) and:

  mint    captures each list scope dict from the real get_conversations_without_photos /
          get_home_hybrid_conversations (query_scope is intercepted before any read), hashes it
          with query_scope, mints a cursor with encode_cursor, and records decode_cursor's verdict
          on every edge case. Writes python_minted.json.
  decode  reads Go-minted tokens (JSON on stdin) and records decode_cursor's verdict on each.
          Writes go_minted.json.

No Firestore, Redis or network: the Firestore client is replaced before the first call, and
Google credentials point at a file google-auth rejects.
"""

import argparse
import base64
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

SECRET = 'pagecursor-synthetic-test-secret-not-a-real-key'
NOW = 1797300000  # 2026-12-15T00:40:00Z, the frozen time.time() of every mint and decode
UID = 'uid-synthetic-1'


def isolate():
    stub = tempfile.mkdtemp(prefix='pagecursor-no-adc-')
    path = os.path.join(stub, 'adc.json')
    with open(path, 'w', encoding='utf-8') as handle:
        handle.write('{"type": "pagecursor_oracle_has_no_google_credentials"}')
    os.environ['GOOGLE_APPLICATION_CREDENTIALS'] = path
    os.environ['CLOUDSDK_CONFIG'] = stub
    os.environ.pop('GOOGLE_CLOUD_PROJECT', None)
    os.environ['ENCRYPTION_SECRET'] = SECRET
    os.environ.pop('FSR_CONVERSATION_CURSOR_TTL_SECONDS', None)


class Captured(Exception):
    pass


class FakeFirestore:
    """Every query builder call returns itself; a read would fail loudly."""

    def __getattr__(self, name):
        if name in {'collection', 'document', 'where', 'order_by', 'start_at', 'start_after', 'select', 'limit'}:
            return lambda *a, **k: self
        raise AssertionError(f'oracle reached Firestore: {name}')


def load(backend):
    sys.path.insert(0, backend)
    from google.api_core.datetime_helpers import DatetimeWithNanoseconds
    from pydantic import TypeAdapter

    from database import conversations as db
    from utils import conversation_page_cursor as codec

    codec.time = SimpleNamespace(time=lambda: CLOCK['now'])
    db.db = FakeFirestore()
    db._conversation_list_cursor_enabled = lambda uid: True
    return SimpleNamespace(db=db, codec=codec, DWN=DatetimeWithNanoseconds, parse=TypeAdapter(datetime).validate_python)


CLOCK = {'now': NOW}


def scope_of(o, call):
    captured = {}

    def capture(filters):
        captured.update(filters)
        raise Captured()

    o.db.query_scope = capture
    try:
        call()
    except Captured:
        pass
    assert captured, 'query_scope was not reached'
    return captured


def router_options(o, q):
    """routers/conversations.py get_conversations: parameter handling, then the options dict."""
    statuses = q.get('statuses', 'processing,completed')
    if len(statuses) == 0:
        statuses = 'processing,completed'
    sources = q.get('sources')
    source_list = [s.strip() for s in sources.split(',') if s.strip()] if sources else []
    status_filter = statuses.split(',') if len(statuses) > 0 else []
    include_discarded = q.get('include_discarded', False)
    starred, folder_id = q.get('starred'), q.get('folder_id')
    start = o.parse(q['start_date']) if 'start_date' in q else None
    end = o.parse(q['end_date']) if 'end_date' in q else None
    reveal = include_discarded or sources or folder_id or starred is not None or statuses != 'processing,completed'
    options = dict(
        include_discarded=include_discarded,
        statuses=status_filter,
        sources=source_list,
        start_date=start,
        end_date=end,
        folder_id=folder_id,
        starred=starred,
        budget=None,
        list_fields_only=False,
        presentation=True,
        include_recordings=status_filter == ['in_progress'],
        capture_only=status_filter == ['in_progress'],
        hide_home=not reveal,
        show_held=False,
    )
    request = dict(
        owner=UID,
        statuses=status_filter,
        sources=source_list,
        include_discarded=include_discarded,
        start=q.get('start_date'),
        start_naive=start is not None and start.tzinfo is None,
        end=q.get('end_date'),
        end_naive=end is not None and end.tzinfo is None,
        folder_id=folder_id,
        starred=starred,
    )
    return options, request


CUTOFF = '2026-12-10T08:00:00.123456789Z'
FENCE = '2026-12-01T00:00:00-08:00'

# name -> (query parameters, read): read is plain, indexed, recent, tail or tail-fence.
SCOPES = {
    'pagecursor-plain': ({}, 'plain'),
    'pagecursor-default-status': ({'statuses': ''}, 'plain'),
    'pagecursor-one-status': ({'statuses': 'completed'}, 'plain'),
    'pagecursor-archive': ({'include_discarded': True}, 'plain'),
    'pagecursor-capture': ({'statuses': 'in_progress'}, 'plain'),
    'pagecursor-sources': ({'sources': 'omi'}, 'plain'),
    'pagecursor-sources-many': ({'sources': 'friend, omi', 'statuses': 'completed'}, 'plain'),
    'pagecursor-aware-dated': ({'start_date': '2026-12-01T00:00:00Z', 'end_date': '2026-12-14T23:59:59.5+05:30'}, 'plain'),
    'pagecursor-naive-dated': ({'start_date': '2026-12-01T00:00:00', 'end_date': '2026-12-14T23:59:59.000250'}, 'plain'),
    'pagecursor-folder': ({'folder_id': 'folder-synthetic-1'}, 'plain'),
    'pagecursor-folder-escapes': ({'folder_id': 'fé "q" \\ \U0001f600\t\x7f'}, 'plain'),
    'pagecursor-starred': ({'starred': True}, 'plain'),
    'pagecursor-unstarred': ({'starred': False}, 'plain'),
    'pagecursor-indexed-home': ({}, 'indexed'),
    'pagecursor-recent-branch': ({}, 'recent'),
    'pagecursor-tail-branch': ({}, 'tail'),
    'pagecursor-tail-branch-fence': ({}, 'tail-fence'),
}


def capture_scope(o, q, read):
    options, request = router_options(o, q)
    get = o.db.get_conversations_without_photos
    cutoff = None
    if read == 'plain':
        call = lambda: get(UID, 25, 0, cursor=None, cursor_page={}, list_route='conversations', **options)
    elif read == 'indexed':
        # No production caller passes indexed_home=True on origin/main; this is the function's own rule.
        call = lambda: get(UID, 25, 0, cursor=None, cursor_page={}, indexed_home=True, **options)
    elif read == 'recent':
        cutoff = o.DWN.from_rfc3339(CUTOFF)
        call = lambda: o.db.get_home_hybrid_conversations(
            UID, limit=25, cutoff_at=cutoff, cursor=None, cursor_page={}, **options
        )
    else:
        cutoff = o.DWN.from_rfc3339(CUTOFF) if read == 'tail' else datetime.fromisoformat(FENCE)
        call = lambda: get(UID, 25, 0, cursor=None, cursor_page={}, home_branch='tail', home_cutoff=cutoff, **options)
    filters = scope_of(o, call)
    request.update(
        indexed_home=read == 'indexed',
        branch={'recent': 'recent', 'tail': 'tail', 'tail-fence': 'tail'}.get(read, ''),
        cutoff=None if cutoff is None else (CUTOFF if read != 'tail-fence' else FENCE),
    )
    return filters, request


URLSAFE = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_'


def trailing_bits(token):
    """The same bytes with a non-zero unused low bit in the last character (len % 4 != 0)."""
    assert len(token) % 4, 'token has no unused bits'
    return token[:-1] + URLSAFE[URLSAFE.index(token[-1]) ^ 1]


def verdict(o, token, scope, now):
    CLOCK['now'] = now
    try:
        stamp, doc_id = o.codec.decode_cursor(token, scope)
    except ValueError:
        return {'ok': False}
    finally:
        CLOCK['now'] = NOW
    return {'ok': True, 'ts': o.DWN.rfc3339(stamp) if isinstance(stamp, o.DWN) else stamp.isoformat(), 'id': doc_id}


def forge(o, payload):
    return base64.urlsafe_b64encode(o.codec._signature(payload) + payload).decode().rstrip('=')


def decode_cases(o, scope):
    mint = o.codec.encode_cursor
    nanos = o.DWN.from_rfc3339('2026-12-14T10:11:12.123456789Z')
    base = mint(nanos, 'conv-synthetic-1', scope)
    flip = lambda t, i: t[:i] + ('A' if t[i] != 'A' else 'B') + t[i + 1 :]
    payload = lambda **kw: json.dumps(
        {'v': 1, 'ts': '2026-12-14T10:11:12.5Z', 'id': 'conv-forged', 'scope': scope, 'issued': NOW, **kw},
        separators=(',', ':'),
        sort_keys=True,
    ).encode()
    other_secret = os.environ['ENCRYPTION_SECRET']
    os.environ['ENCRYPTION_SECRET'] = 'another-synthetic-secret'
    foreign = mint(nanos, 'conv-synthetic-1', scope)
    os.environ['ENCRYPTION_SECRET'] = other_secret
    cases = {
        'pagecursor-ok-nanos': (base, NOW),
        'pagecursor-ok-whole-second': (mint(o.DWN.from_rfc3339('2026-12-14T10:11:12Z'), 'c2', scope), NOW),
        'pagecursor-ok-half-second': (mint(o.DWN.from_rfc3339('2026-12-14T10:11:12.5Z'), 'c3', scope), NOW),
        'pagecursor-ok-isoformat': (
            mint(datetime(2026, 12, 14, 15, 41, 12, 250, tzinfo=timezone(timedelta(hours=5, minutes=30))), 'c4', scope),
            NOW,
        ),
        'pagecursor-ok-isoformat-whole': (mint(datetime(2026, 12, 14, tzinfo=timezone.utc), 'c5', scope), NOW),
        'pagecursor-ok-unicode-id': (mint(nanos, 'conv-é-\U0001f600', scope), NOW),
        'pagecursor-ok-id-1500-bytes': (mint(nanos, 'x' * 1500, scope), NOW),
        'pagecursor-bad-id-1501-bytes': (mint(nanos, 'x' * 1501, scope), NOW),
        'pagecursor-bad-id-slash': (mint(nanos, 'a/b', scope), NOW),
        'pagecursor-bad-id-dot': (mint(nanos, '.', scope), NOW),
        'pagecursor-bad-id-dotdot': (mint(nanos, '..', scope), NOW),
        'pagecursor-bad-id-empty': (mint(nanos, '', scope), NOW),
        'pagecursor-tampered-payload': (flip(base, 60), NOW),
        'pagecursor-tampered-signature': (flip(base, 3), NOW),
        'pagecursor-wrong-secret': (foreign, NOW),
        'pagecursor-ttl-edge': (base, NOW + 3600),
        'pagecursor-expired': (base, NOW + 3601),
        'pagecursor-skew-60s': (base, NOW - 60),
        'pagecursor-skew-61s': (base, NOW - 61),
        'pagecursor-oversize-signed': (forge(o, payload(scope=scope, pad='x' * 3100)), NOW),
        'pagecursor-oversize-4097': ('A' * 4097, NOW),
        'pagecursor-empty': ('', NOW),
        'pagecursor-garbage': ('not a cursor!', NOW),
        'pagecursor-short': ('AAAA', NOW),
        'pagecursor-padded': (base + '=' * (-len(base) % 4), NOW),
        'pagecursor-std-alphabet': (base.replace('-', '+').replace('_', '/'), NOW),
        'pagecursor-trailing-bits': (trailing_bits(base), NOW),
        'pagecursor-forged-v-float': (forge(o, payload(v=1.0)), NOW),
        'pagecursor-forged-v-true': (forge(o, payload(v=True)), NOW),
        'pagecursor-forged-v-2': (forge(o, payload(v=2)), NOW),
        'pagecursor-forged-issued-float': (forge(o, payload(issued=1.0)), NOW),
        'pagecursor-forged-issued-null': (forge(o, payload(issued=None)), NOW),
        'pagecursor-forged-ts-suffix': (forge(o, payload(ts='2026-12-14T10:11:12.5Z trailing')), NOW),
        'pagecursor-forged-ts-10-digits': (forge(o, payload(ts='2026-12-14T10:11:12.1234567890Z')), NOW),
        'pagecursor-forged-ts-no-zone': (forge(o, payload(ts='2026-12-14T10:11:12')), NOW),
        'pagecursor-forged-ts-number': (forge(o, payload(ts=5)), NOW),
        'pagecursor-forged-ts-feb-30': (forge(o, payload(ts='2026-02-30T10:11:12Z')), NOW),
        'pagecursor-forged-extra-data': (forge(o, payload() + b' {}'), NOW),
        'pagecursor-forged-trailing-space': (forge(o, payload() + b' \n'), NOW),
        'pagecursor-forged-array': (forge(o, b'[1]'), NOW),
    }
    return [dict(name=name, token=token, scope=scope, now=now, python=verdict(o, token, scope, now))
            for name, (token, now) in cases.items()]


def mint_fixture(o):
    out = {'secret': SECRET, 'issued': NOW, 'scopes': [], 'decodes': []}
    stamp = o.DWN.from_rfc3339('2026-12-14T10:11:12.123456789Z')
    for name, (q, read) in SCOPES.items():
        filters, request = capture_scope(o, q, read)
        scope = o.codec.query_scope(filters)
        token = o.codec.encode_cursor(stamp, 'conv-synthetic-1', scope)
        out['scopes'].append(
            dict(
                name=name,
                request=request,
                scope_json=json.dumps(filters, sort_keys=True, default=str),
                scope=scope,
                ts=stamp.rfc3339(),
                id='conv-synthetic-1',
                token=token,
                python=verdict(o, token, scope, NOW),
            )
        )
    out['decodes'] = decode_cases(o, out['scopes'][0]['scope'])
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('mode', choices=['mint', 'decode'])
    parser.add_argument('--backend', required=True)
    args = parser.parse_args()
    isolate()
    o = load(os.path.abspath(args.backend))
    if args.mode == 'mint':
        out = mint_fixture(o)
    else:
        out = json.load(sys.stdin)
        for case in out['tokens']:
            case['python'] = verdict(o, case['token'], case['scope'], case['now'])
    json.dump(out, sys.stdout, indent=1, sort_keys=True, ensure_ascii=True)
    sys.stdout.write('\n')


if __name__ == '__main__':
    main()
