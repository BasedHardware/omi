"""`then.taps`: what Python does at each component boundary of the conversations read stack.

The contract is KB `projects/backend-target-architecture/apid-conversations-components-2026-12-15.md`
section 5 (SCA-9191). For one request, every oracle function below is wrapped; each call is one tap:

    {"component": <C1..C12 package>, "oracle": "<module>:<function>",
     "input": <Value>, "output": <Value>} or {..., "error": "<ExceptionType>[: status detail]"}

`then.taps` holds them packed (`pack`: gzip and base64 of the compact JSON array, with `count`);
`conv_split.py` unpacks. `input` is a `mapValue` of the call's bound arguments (infrastructure arguments are left out).
`output` is a `mapValue` with `return` (the return value) and, when the call changed an argument
in place, `mutated` (each changed argument, after the call). Every value uses the Firestore REST
`Value` encoding: `integerValue` versus `doubleValue`, `bytesValue` base64, `timestampValue` in
UTC with the stored precision. A naive datetime is `{"$naive": timestampValue}` in a `mapValue`;
any other object is a `mapValue` holding `$type` and its plain attributes.

Two taps are composed instead of wrapped, because Python computes them inline:
- `convstore` `firestore:run_query` / `firestore:batch_get` / `firestore:run_aggregation_query`:
  every window the request streamed (structured query, document ids in order), for the C7 replay.
- `homemode` `routers.conversations:read_page`: the Home negotiation of `get_conversations`
  (a closure): its inputs (query, mode header, the facts it read) and what it chose.

A call repeated with identical arguments and answer is kept once. `conv_split.py` copies each
component's taps into that component's `testdata`.
"""

from __future__ import annotations

import base64
import dataclasses
import datetime as _dt
import enum
import gzip
import importlib
import inspect
import json
import sys
import threading
import time
from typing import Any

# (component, module, attribute). A dotted attribute is a method on a class.
ORACLES: list[tuple[str, str, str]] = [
    # C1 storedcodec
    ('storedcodec', 'database.transcript_pointer', 'decode_stored_transcript'),
    ('storedcodec', 'database.conversations', '_reveal_json_value'),
    ('storedcodec', 'database.conversations', '_decrypt_conversation_data'),
    # C2 rowprep
    ('rowprep', 'database.conversations', 'prepare_conversation_for_read'),
    # C3 rowfacts (each carries the Firestore reads it cost)
    ('rowfacts', 'database.notifications', 'get_cached_user_time_zone'),
    ('rowfacts', 'database.recurring_voices', 'suggestable_ids'),
    ('rowfacts', 'utils.agent_capabilities.transcripts', 'load_entries'),
    # C4 rowvisible
    ('rowvisible', 'database.conversations', 'is_visible_conversation'),
    ('rowvisible', 'database.conversations', '_Scout.hidden'),
    ('rowvisible', 'utils.conversations.fragment_visibility', 'is_settling_fragment'),
    ('rowvisible', 'utils.conversations.fragment_visibility', 'held_for_notes'),
    ('rowvisible', 'utils.conversations.fragment_visibility', 'is_completed_rule_discard'),
    ('rowvisible', 'utils.sync.bridge_pending', 'hidden'),
    ('rowvisible', 'utils.sync.bridge_pending', 'hidden_from_default_detail'),
    ('rowvisible', 'utils.conversations.transcribing_hold', 'applies'),
    ('rowvisible', 'routers.conversations', '_assert_detail_visible'),
    # C5 pagecursor
    ('pagecursor', 'utils.conversation_page_cursor', 'encode_cursor'),
    ('pagecursor', 'utils.conversation_page_cursor', 'decode_cursor'),
    ('pagecursor', 'utils.conversation_page_cursor', 'query_scope'),
    # C6 pagefill
    ('pagefill', 'database.conversations', 'get_conversations_without_photos'),
    ('pagefill', 'database.conversations', 'get_home_hybrid_conversations'),
    ('pagefill', 'database.conversations', '_collect_visible_conversation_page'),
    ('pagefill', 'database.conversations', '_collect_cursor_conversation_page'),
    ('pagefill', 'utils.other.list_budget', 'ListReadBudget.charge'),
    ('pagefill', 'utils.other.list_budget', 'ListReadBudget.check'),
    ('pagefill', 'utils.other.list_budget', 'ListReadBudget.mark_exhausted'),
    # C7 convstore (plus the composed Firestore windows)
    ('convstore', 'database.conversations', 'get_conversation'),
    ('convstore', 'database.conversations', 'get_sync_redirected_conversation'),
    ('convstore', 'database.users', 'get_user_subscription'),
    # C9 homemode facts (the negotiation itself is composed)
    ('homemode', 'config.conversations_v3', 'conversations_v3_enabled'),
    ('homemode', 'config.conversations_v3', 'v3_intake_held_out'),
    ('homemode', 'database.home_visibility_index', 'enabled'),
    ('homemode', 'database.home_visibility_index', 'audit_enabled'),
    ('homemode', 'database.home_visibility_index', 'cutoff'),
    ('homemode', 'database.home_visibility_index', 'writer_fence'),
    ('homemode', 'utils.conversations.beta_client_marker', 'client_seen_cached'),
    ('homemode', 'utils.conversations.v3.client_capability', 'capable_cached'),
    # C10 homeproject
    ('homeproject', 'utils.conversations.home_step', 'project'),
    ('homeproject', 'utils.conversations.transcribing_hold', 'project'),
    ('homeproject', 'utils.conversations.transcribing_hold', 'retry_wire'),
    ('homeproject', 'utils.conversations.transcribing_hold', 'deadline'),
    ('homeproject', 'utils.conversations.transcribing_hold', 'read_admissions'),
    ('homeproject', 'utils.conversations.historical_projection', 'project'),
    ('homeproject', 'utils.conversations.render', 'redact_conversation_for_list'),
    ('homeproject', 'utils.conversations.render', 'redact_conversations_for_list'),
    # C11 detailread
    ('detailread', 'routers.conversations', '_get_valid_conversation_by_id'),
    ('detailread', 'database.sync_conversation_snapshot', 'read_redirected'),
    ('detailread', 'database.conversations_v3_processing', 'read_live_summary'),
    ('detailread', 'config.conversations_v3', 'live_recap_enabled'),
    ('detailread', 'utils.conversations.render', 'redact_legacy_live_recap_sections'),
    ('detailread', 'routers.conversations', 'present_generated_note_sections'),
    ('detailread', 'utils.llm.meeting_notes_validation', 'repair_note_citations'),
    # C12 convwire: the handler's return value and FastAPI's response_model serialization
    ('convwire', 'fastapi.routing', 'serialize_response'),
]

# Arguments that are plumbing, not data: clients, budgets, callbacks, the request itself.
SKIP_ARGS = {
    'firestore_client', 'client', 'read_budget', 'budget', 'transaction', 'tx', 'request', 'response',
    'executor', 'on_prepared', 'field', 'endpoint_ctx', 'is_coroutine', 'read_site', 'db_client',
}  # fmt: skip
COST_COMPONENTS = {'rowfacts', 'convstore'}
# The real clock, saved before the request freezes `time.time` at given.clock.
_real_time = time.time
MAX_DEPTH = 48


class _Tracer:
    def __init__(self, project: str):
        self.project = project
        self.lock = threading.Lock()
        self.taps: list[dict] = []
        self.active = False

    def reads(self) -> int | None:
        try:
            from testing import firestore_operation_meter as meter

            state = meter._active_state()
        except Exception:  # noqa: BLE001 - the meter is optional for a tap
            return None
        return state.summary()['firestore_reads'] if state is not None and hasattr(state, 'summary') else None

    def add(self, tap: dict) -> None:
        with self.lock:
            self.taps.append(tap)


def value(obj: Any, depth: int = 0) -> dict:
    """One Python value in the Firestore REST `Value` encoding."""
    if depth > MAX_DEPTH:
        return {'mapValue': {'fields': {'$type': {'stringValue': 'depth-limit'}}}}
    if obj is None:
        return {'nullValue': None}
    if isinstance(obj, bool):
        return {'booleanValue': obj}
    if isinstance(obj, enum.Enum):
        return value(obj.value, depth + 1)
    if isinstance(obj, int):
        return {'integerValue': str(obj)}
    if isinstance(obj, float):
        if obj != obj or obj in (float('inf'), float('-inf')):
            return {'doubleValue': str(obj)}
        return {'doubleValue': obj}
    if isinstance(obj, str):
        return {'stringValue': obj}
    if isinstance(obj, (bytes, bytearray, memoryview)):
        return {'bytesValue': base64.b64encode(bytes(obj)).decode('ascii')}
    if isinstance(obj, _dt.datetime):
        if obj.tzinfo is None:
            return {'mapValue': {'fields': {'$naive': {'timestampValue': _rfc3339(obj)}}}}
        return {'timestampValue': _rfc3339(obj)}
    if isinstance(obj, _dt.date):
        return {'mapValue': {'fields': {'$date': {'stringValue': obj.isoformat()}}}}
    if isinstance(obj, _dt.timedelta):
        return {'mapValue': {'fields': {'$seconds': {'doubleValue': obj.total_seconds()}}}}
    if isinstance(obj, dict) or _is_mapping(obj):
        return {'mapValue': {'fields': {str(k): value(v, depth + 1) for k, v in obj.items()}}}
    if isinstance(obj, (list, tuple)):
        return {'arrayValue': {'values': [value(v, depth + 1) for v in obj]}}
    if isinstance(obj, (set, frozenset)):
        return {'arrayValue': {'values': [value(v, depth + 1) for v in sorted(obj, key=repr)]}}
    special = _special(obj, depth)
    if special is not None:
        return special
    fields = {'$type': {'stringValue': type(obj).__name__}}
    attrs = vars(obj) if hasattr(obj, '__dict__') else {}
    for name, item in sorted(attrs.items()):
        # No floats: on a plumbing object they are monotonic deadlines, not data.
        if isinstance(item, (type(None), bool, int, str, _dt.datetime, enum.Enum)):
            fields[name] = value(item, depth + 1)
    return {'mapValue': {'fields': fields}}


def _is_mapping(obj: Any) -> bool:
    from collections.abc import Mapping

    return isinstance(obj, Mapping)


def _rfc3339(instant: _dt.datetime) -> str:
    if instant.tzinfo is not None:
        instant = instant.astimezone(_dt.timezone.utc)
    nanos = getattr(instant, 'nanosecond', None)
    base = instant.replace(tzinfo=None).strftime('%Y-%m-%dT%H:%M:%S')
    if nanos:
        return f'{base}.{nanos:09d}Z'
    if instant.microsecond:
        return f'{base}.{instant.microsecond:06d}Z'
    return f'{base}Z'


def _special(obj: Any, depth: int) -> dict | None:
    name = type(obj).__name__
    if hasattr(obj, 'model_dump') and callable(obj.model_dump):  # pydantic
        try:
            dumped = obj.model_dump()
        except Exception:  # noqa: BLE001
            dumped = None
        if dumped is not None:
            return {'mapValue': {'fields': {'$model': {'stringValue': name}, 'value': value(dumped, depth + 1)}}}
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return {
            'mapValue': {
                'fields': {
                    '$type': {'stringValue': name},
                    **{f.name: value(getattr(obj, f.name), depth + 1) for f in dataclasses.fields(obj)},
                }
            }
        }
    if name in {'DocumentSnapshot'} and hasattr(obj, 'to_dict'):
        return {
            'mapValue': {
                'fields': {
                    '$type': {'stringValue': name},
                    'id': value(obj.id),
                    'exists': value(bool(obj.exists)),
                    'fields': value(obj.to_dict(), depth + 1),
                    'update_time': value(getattr(obj, 'update_time', None)),
                }
            }
        }
    if name in {'DocumentReference', 'AsyncDocumentReference'} and hasattr(obj, 'path'):
        return {'referenceValue': obj.path}
    if hasattr(obj, '_to_protobuf') and name in {'Query', 'CollectionReference', 'CollectionGroup'}:
        try:
            return {'mapValue': {'fields': {'$query': value(_proto_dict(obj._to_protobuf()), depth + 1)}}}
        except Exception:  # noqa: BLE001
            return None
    if name == 'HTTPException' or isinstance(obj, BaseException):
        return {'stringValue': _error(obj)}
    if callable(obj) and not hasattr(obj, '__dict__'):
        return {'mapValue': {'fields': {'$type': {'stringValue': 'callable'}}}}
    return None


def _proto_dict(message: Any) -> Any:
    from google.protobuf.json_format import MessageToDict

    raw = getattr(message, '_pb', message)
    return MessageToDict(raw)


def _error(error: BaseException) -> str:
    status = getattr(error, 'status_code', None)
    if status is not None:
        return f'{type(error).__name__}: {status} {getattr(error, "detail", "")}'
    return type(error).__name__


def _bind(signature: inspect.Signature | None, args: tuple, kwargs: dict) -> dict:
    if signature is None:
        return {**{f'arg{i}': a for i, a in enumerate(args)}, **kwargs}
    try:
        bound = signature.bind_partial(*args, **kwargs)
    except TypeError:
        return {**{f'arg{i}': a for i, a in enumerate(args)}, **kwargs}
    out = {}
    for name, item in bound.arguments.items():
        kind = signature.parameters[name].kind
        if kind is inspect.Parameter.VAR_KEYWORD:
            out.update({k: v for k, v in item.items()})
        elif kind is inspect.Parameter.VAR_POSITIONAL:
            out.update({f'{name}{i}': v for i, v in enumerate(item)})
        else:
            out[name] = item
    return {k: v for k, v in out.items() if k not in SKIP_ARGS and not callable_only(v)}


def callable_only(item: Any) -> bool:
    return callable(item) and (inspect.isfunction(item) or inspect.ismethod(item) or inspect.isbuiltin(item))


def _wrap(tracer: _Tracer, component: str, oracle: str, fn: Any) -> Any:
    try:
        signature = inspect.signature(fn)
    except (TypeError, ValueError):
        signature = None

    def before(args, kwargs):
        bound = _bind(signature, args, kwargs)
        encoded = {k: value(v) for k, v in bound.items()}
        return bound, encoded, (tracer.reads() if component in COST_COMPONENTS else None)

    def after(state, result=None, error=None):
        bound, encoded, reads = state
        tap = {'component': component, 'oracle': oracle, 'input': {'mapValue': {'fields': encoded}}}
        if error is not None:
            tap['error'] = _error(error)
        else:
            out = {'return': value(_wire(result) if component == 'convwire' else result)}
            mutated = {}
            for name, item in bound.items():
                now = value(item)
                if now != encoded[name]:
                    mutated[name] = now
            if mutated:
                out['mutated'] = {'mapValue': {'fields': mutated}}
            if reads is not None:
                spent = tracer.reads()
                if spent is not None:
                    out['firestore_reads'] = value(spent - reads)
            tap['output'] = {'mapValue': {'fields': out}}
        tracer.add(tap)

    if inspect.iscoroutinefunction(fn):

        async def async_wrapper(*args, **kwargs):
            if not tracer.active:
                return await fn(*args, **kwargs)
            state = before(args, kwargs)
            try:
                result = await fn(*args, **kwargs)
            except BaseException as error:
                after(state, error=error)
                raise
            after(state, result=result)
            return result

        wrapper = async_wrapper
    else:

        def wrapper(*args, **kwargs):
            if not tracer.active:
                return fn(*args, **kwargs)
            state = before(args, kwargs)
            try:
                result = fn(*args, **kwargs)
            except BaseException as error:
                after(state, error=error)
                raise
            after(state, result=result)
            return result

    wrapper.__wrapped__ = fn
    wrapper.__name__ = getattr(fn, '__name__', 'tap')
    wrapper.__qualname__ = getattr(fn, '__qualname__', 'tap')
    return wrapper


def _wire(result: Any) -> Any:
    """FastAPI may hand back JSON bytes (dump_json); the tap stores the parsed JSON."""
    if isinstance(result, (bytes, bytearray)):
        try:
            return json.loads(result)
        except ValueError:
            return result
    return result


def _install_oracles(tracer: _Tracer) -> list[str]:
    """Wrap every oracle; rebinding each module-level alias of the same function object."""
    missing = []
    for component, module_name, attribute in ORACLES:
        try:
            module = importlib.import_module(module_name)
        except Exception:  # noqa: BLE001
            missing.append(f'{module_name}:{attribute}')
            continue
        owner, _, name = attribute.rpartition('.')
        holder = getattr(module, owner) if owner else module
        original = getattr(holder, name, None)
        if original is None:
            missing.append(f'{module_name}:{attribute}')
            continue
        if owner:
            original = holder.__dict__[name]
        wrapped = _wrap(tracer, component, f'{module_name}:{attribute}', original)
        setattr(holder, name, wrapped)
        if owner:
            continue
        for other in list(sys.modules.values()):
            if other is None or other is module:
                continue
            try:
                names = [k for k, v in vars(other).items() if v is original]
            except Exception:  # noqa: BLE001
                continue
            for alias in names:
                setattr(other, alias, wrapped)
    return missing


def _relative(name: str) -> str:
    return name.split('/documents/', 1)[1] if '/documents/' in name else name


def _install_windows(tracer: _Tracer) -> None:
    """Every Firestore query, lookup and aggregation the request sent, with what came back."""
    from google.cloud.firestore_v1.services.firestore.client import FirestoreClient

    def request_of(args, kwargs):
        return kwargs.get('request', args[0] if args else None)

    def describe(request) -> dict:
        raw = _proto_dict(request) if hasattr(request, '_pb') or hasattr(request, 'DESCRIPTOR') else dict(request)
        for key in ('transaction', 'newTransaction', 'readTime', 'consistencySelector'):
            raw.pop(key, None)
        if 'parent' in raw:
            raw['parent'] = _relative(raw['parent'])
        if 'documents' in raw:
            raw['documents'] = [_relative(d) for d in raw['documents']]
        if 'database' in raw:
            raw.pop('database')
        return raw

    run_query = FirestoreClient.run_query

    def traced_run_query(self, *args, **kwargs):
        stream = run_query(self, *args, **kwargs)
        if not tracer.active:
            return stream
        query = describe(request_of(args, kwargs))
        reads = tracer.reads()

        def counted():
            ids = []
            try:
                for item in stream:
                    document = getattr(item, 'document', None)
                    if document is not None and getattr(document, 'name', ''):
                        ids.append(_relative(document.name))
                    yield item
            finally:
                tracer.add(_window('run_query', query, {'ids': ids}, reads, tracer))

        return counted()

    FirestoreClient.run_query = traced_run_query

    batch_get = FirestoreClient.batch_get_documents

    def traced_batch_get(self, *args, **kwargs):
        stream = batch_get(self, *args, **kwargs)
        if not tracer.active:
            return stream
        query = describe(request_of(args, kwargs))
        reads = tracer.reads()

        def counted():
            found, missing = [], []
            try:
                for item in stream:
                    if getattr(item, 'found', None) is not None and getattr(item.found, 'name', ''):
                        found.append(_relative(item.found.name))
                    elif getattr(item, 'missing', ''):
                        missing.append(_relative(item.missing))
                    yield item
            finally:
                tracer.add(_window('batch_get', query, {'found': found, 'missing': missing}, reads, tracer))

        return counted()

    FirestoreClient.batch_get_documents = traced_batch_get

    aggregation = getattr(FirestoreClient, 'run_aggregation_query', None)
    if aggregation is not None:

        def traced_aggregation(self, *args, **kwargs):
            stream = aggregation(self, *args, **kwargs)
            if not tracer.active:
                return stream
            query = describe(request_of(args, kwargs))
            reads = tracer.reads()

            def counted():
                results = []
                try:
                    for item in stream:
                        result = getattr(item, 'result', None)
                        if result is not None:
                            results.append(_proto_dict(result))
                        yield item
                finally:
                    tracer.add(_window('run_aggregation_query', query, {'results': results}, reads, tracer))

            return counted()

        FirestoreClient.run_aggregation_query = traced_aggregation


def _window(kind: str, query: dict, result: dict, reads: int | None, tracer: _Tracer) -> dict:
    out = {k: value(v) for k, v in result.items()}
    if reads is not None:
        spent = tracer.reads()
        if spent is not None:
            out['firestore_reads'] = value(spent - reads)
    return {
        'component': 'convstore',
        'oracle': f'firestore:{kind}',
        'input': value(query),
        'output': {'mapValue': {'fields': out}},
    }


def _home_negotiation(case: dict, taps: list[dict]) -> dict | None:
    """Compose the `read_page` closure's tap from the request and the calls it made."""
    when = case['when']
    if when.get('method') != 'GET' or when.get('path') != '/v1/conversations':
        return None
    facts: dict[str, list] = {}
    page_call = None
    for tap in taps:
        if tap['component'] == 'homemode':
            facts.setdefault(tap['oracle'].rsplit(':', 1)[1], []).append(
                tap.get('output', {}).get('mapValue', {}).get('fields', {}).get('return', {'nullValue': None})
                if 'error' not in tap
                else {'stringValue': 'error: ' + tap['error']}
            )
        if tap['oracle'] in {
            'database.conversations:get_home_hybrid_conversations',
            'database.conversations:get_conversations_without_photos',
        }:
            page_call = page_call or []
            page_call.append(tap)
    if page_call is None:
        return None
    headers = {name.lower(): text for name, text in when.get('headers') or []}
    chosen = []
    for tap in page_call:
        fields = tap['input']['mapValue']['fields']
        chosen.append(
            {
                'mapValue': {
                    'fields': {
                        'read': {'stringValue': 'indexed' if 'hybrid' in tap['oracle'] else 'legacy'},
                        'offset': fields.get('offset', {'integerValue': '0'}),
                        'cursor': fields.get('cursor', {'nullValue': None}),
                        'cutoff_at': fields.get('cutoff_at', {'nullValue': None}),
                        'show_held': fields.get('show_held', {'nullValue': None}),
                        'error': {'stringValue': tap['error']} if 'error' in tap else {'nullValue': None},
                    }
                }
            }
        )
    return {
        'component': 'homemode',
        'oracle': 'routers.conversations:read_page',
        'input': value(
            {
                'query': [list(pair) for pair in when.get('query') or []],
                'mode_header': headers.get('x-omi-home-page-mode'),
            }
        ),
        'facts': {'mapValue': {'fields': {k: {'arrayValue': {'values': v}} for k, v in sorted(facts.items())}}},
        'output': {'mapValue': {'fields': {'reads': {'arrayValue': {'values': chosen}}}}},
    }


def start(run) -> Any:
    """The `taps` emitter: install the tracer, return its finish()."""
    if run.case.get('unit') != 'conversations-read':
        return lambda: None
    tracer = _Tracer(run.project)
    missing = _install_oracles(tracer)
    _install_windows(tracer)
    tracer.active = True

    def finish():
        tracer.active = False
        # A call repeated with the same arguments and the same answer is kept once: rows pass
        # the same predicates several times per request.
        taps, seen = [], set()
        for tap in tracer.taps:
            key = json.dumps(tap, sort_keys=True)
            if key not in seen:
                seen.add(key)
                taps.append(tap)
        negotiation = _home_negotiation(run.case, taps)
        if negotiation is not None:
            facts = negotiation.pop('facts')
            negotiation['input']['mapValue']['fields']['facts'] = facts
            taps.append(negotiation)
        if missing:
            taps.append(
                {
                    'component': '_recorder',
                    'oracle': 'missing',
                    'input': value(sorted(missing)),
                    'output': {'nullValue': None},
                }
            )
        if not taps:
            return None
        taps = json.loads(json.dumps(taps).replace(run.project, '<project>'))
        # Mask the store's update times (and anything else on the real clock) the way `then` is
        # masked, then pack: the recorder's indented canonical JSON of nested REST values is
        # ten times the compact size. `conv_split.py` unpacks it into each component's testdata.
        from .app import _mask_server_time

        hits: list[str] = []
        # From well before the seed (given.clock is at least a day from the real clock).
        taps = _mask_server_time(taps, (started - 600.0, _real_time()), hits, '/taps')
        return pack(taps)

    started = _real_time()
    return finish


def pack(taps: list) -> dict:
    """`then.taps`: gzip (mtime 0) of the compact JSON array, base64, with the tap count."""
    raw = json.dumps(taps, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
    return {
        'count': len(taps),
        'encoding': 'gzip+base64',
        'data': base64.b64encode(gzip.compress(raw, mtime=0)).decode('ascii'),
    }


def unpack(packed: dict) -> list:
    if packed.get('encoding') != 'gzip+base64':
        raise ValueError(f'then.taps: unknown encoding {packed.get("encoding")!r}')
    return json.loads(gzip.decompress(base64.b64decode(packed['data'])))
