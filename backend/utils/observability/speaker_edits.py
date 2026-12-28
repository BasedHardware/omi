"""Count committed changes on explicit speaker-edit routes once per interaction."""

from contextvars import ContextVar

from fastapi import Request
from prometheus_client import Counter

from utils.journey_metrics_contract import resolve_client_kind_from_headers
from utils.observability.fallback import record_fallback

EDITS = Counter(
    'omi_speaker_label_edits_total',
    'Committed speaker edits per request. Mixed bulk edits prioritize removal of an owner label.',
    ['previous', 'replacement', 'prior_source', 'client', 'go_cohort'],
)
_Changes = set[tuple[str, str, str, str]]
_current: ContextVar[_Changes | None] = ContextVar('speaker_edit', default=None)


def _client(headers):
    agent = headers.get('user-agent', '').lower()
    if agent.startswith(('python', 'curl/', 'httpx/', 'go-http-client/', 'postmanruntime/')):
        return None
    kind = resolve_client_kind_from_headers(headers)
    if kind in ('mobile_android', 'mobile_ios', 'dart_mobile_unknown_os'):
        return 'phone'
    if kind in ('desktop_windows', 'desktop_linux', 'desktop_unknown_os'):
        return 'other_desktop'
    if kind == 'desktop_macos':
        return 'mac'
    if kind == 'web' or (not headers.get('x-app-platform') and agent.startswith('mozilla/')):
        return 'web'
    return None


async def observe_edit(request: Request):
    # Sync routes run in a copied context. Share only closed categories with the worker.
    changes: _Changes = set()
    client = _client(request.headers)
    token = _current.set(changes if client else None)
    try:
        yield
    finally:
        try:
            _current.reset(token)
            if changes:
                # One request can commit several cards. Never hide owner removal
                # behind additions to previously unnamed lines in the same edit.
                removals = {row for row in changes if row[0] == 'owner'}
                previous, replacement, source, cohort = (
                    next(iter(values)) if len(values) == 1 else 'mixed'
                    for values in map(set, zip(*(removals or changes)))
                )
                EDITS.labels(previous, replacement, source, client, cohort).inc()
        except Exception:
            # Observations cannot change the result of a committed edit.
            record_fallback(component='other', from_mode='other', to_mode='none', reason='other', outcome='degraded')


def _identity(segment):
    if segment.get('is_user'):
        return 'owner', None
    person = segment.get('person_id')
    return ('named', person) if person else ('unknown', None)


def _source(segment):
    origin = segment.get('speaker_label_source')
    if origin == 'manual':
        return 'person'
    if origin == 'carried':
        return 'carried'
    match = segment.get('speaker_match_source') or ''
    if match == 'live_embedding':
        return 'live'
    if match == 'conversation_voice':
        # Resolution can also run on live speech. Only attribute proven batch input.
        scope = segment.get('speaker_id_scope') or ''
        return 'upload' if scope.startswith('final:batch:') else 'unknown'
    if match in ('sync_embedding', 'sync_text') or match.startswith(('batch_', 'final_centroid')):
        return 'upload'
    return 'unknown'


def _cohort(uid):
    from utils import omi_flags
    from utils.batch_pipeline.go_unit_slots import GO_UNIT_SPEAKER_CHECKS_FLAG_KEY

    rule = omi_flags.resolve(GO_UNIT_SPEAKER_CHECKS_FLAG_KEY, uid)
    return 'unknown' if rule is None else 'on' if rule.enabled else 'off'


def committed_edit(uid, before, after):
    """Called outside the transaction, only for the segments selected by the commit."""
    changes = _current.get()
    if changes is None:
        return
    by_id = {s['id']: s for s in after if s.get('id')}
    cohort = None
    for old in before:
        new = by_id.get(old.get('id'))
        if new is None or _identity(old) == _identity(new):
            continue
        cohort = cohort or _cohort(uid)
        changes.add((_identity(old)[0], _identity(new)[0], _source(old), cohort))
