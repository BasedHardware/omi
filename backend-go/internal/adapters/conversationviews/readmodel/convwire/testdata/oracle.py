"""Python oracle for convwire (SCA-9191, lane apid-conv-wire).

Run from a checkout's backend/ directory with its venv:

    cd backend && PYTHONPATH=. .venv/bin/python \
        ../backend-go/internal/adapters/conversationviews/readmodel/convwire/testdata/oracle.py

It writes two files beside it, both checked in:
- ../schema_gen.go and ../schema_nested_gen.go: the Pydantic field table of models.conversation.Conversation and every
  model under it, read by introspection, so Go never transcribes a field by hand. Any
  annotation or constraint this script does not know stops it.
- oracle.json: synthetic rows and the bytes FastAPI writes for them through
  response_model=Conversation and response_model=List[Conversation] (the dump_json fast
  path), or the exception it raises. Rows are synthetic; nothing here came from production.

Production images copy only backend/, so models.structured uses its built-in fallback
models, not plugins/omi-plugin-sdk (backend/runtime_images.json). The SDK import is blocked
here so the oracle runs the models production runs.
"""

import base64
import builtins
import copy
import datetime as dt
import enum
import json
import math
import sys
import typing
from pathlib import Path

_real_import = builtins.__import__


def _block_sdk(name, *args, **kwargs):
    if name == 'omi_plugin_sdk' or name.startswith('omi_plugin_sdk.'):
        raise ModuleNotFoundError(name)
    return _real_import(name, *args, **kwargs)


builtins.__import__ = _block_sdk

import annotated_types  # noqa: E402
import pydantic  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from google.api_core.datetime_helpers import DatetimeWithNanoseconds  # noqa: E402
from pydantic import BaseModel  # noqa: E402
from pydantic.fields import FieldInfo  # noqa: E402
from pydantic_core import PydanticUndefined, to_json  # noqa: E402

from models import structured as structured_module  # noqa: E402
from models.conversation import Conversation, ConversationListRow  # noqa: E402
from models.conversation_emoji import CATEGORY_EMOJI, DEFAULT_EMOJI, NEUTRAL_EMOJI  # noqa: E402

HERE = Path(__file__).resolve().parent
assert structured_module.Structured.__module__ == 'models.structured', 'SDK models leaked in'


# ---------------------------------------------------------------- schema


class Unknown(Exception):
    pass


def go_str(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def constraint_parts(metadata) -> list[str]:
    parts = []
    for item in metadata:
        if isinstance(item, annotated_types.MaxLen):
            parts.append(f'maxLen: {item.max_length}')
        elif isinstance(item, annotated_types.MinLen):
            parts.append(f'minLen: {item.min_length}')
        elif isinstance(item, annotated_types.Ge):
            parts.append(f'ge: ptr({float(item.ge)!r})')
        elif isinstance(item, annotated_types.Le):
            parts.append(f'le: ptr({float(item.le)!r})')
        elif type(item).__name__ == 'SkipJsonSchema':
            continue
        elif isinstance(item, pydantic.Strict):
            parts.append('strict: true')
        elif isinstance(item, pydantic.StringConstraints):
            if item.strip_whitespace:
                parts.append('strip: true')
            if item.min_length is not None:
                parts.append(f'minLen: {item.min_length}')
            if item.max_length is not None:
                parts.append(f'maxLen: {item.max_length}')
            if item.pattern is not None:
                parts.append(f'pattern: {go_str(item.pattern)}')
            if item.to_upper or item.to_lower or item.strict:
                raise Unknown(f'string constraint {item!r}')
        elif type(item).__name__ == '_PydanticGeneralMetadata':
            for key, value in item.__dict__.items():
                if key == 'pattern':
                    parts.append(f'pattern: {go_str(value)}')
                elif key == 'allow_inf_nan' and value is False:
                    parts.append('finite: true')
                else:
                    raise Unknown(f'general metadata {key}={value!r}')
        elif isinstance(item, pydantic.BeforeValidator):
            fn = item.func
            if fn.__qualname__ == '_bound_raw_then_strip.<locals>._check':
                cells = dict(zip(fn.__code__.co_freevars, (c.cell_contents for c in fn.__closure__)))
                parts.append(
                    f'before: "bound_strip", boundMax: {cells["max_length"]}, boundMin: {cells.get("min_length", 0)}'
                )
            elif fn.__name__ in ('_reject_numeric_datetime', '_reject_coerced_schema_version'):
                parts.append(f'before: {go_str(fn.__name__)}')
            else:
                raise Unknown(f'before validator {fn.__qualname__}')
        else:
            raise Unknown(f'metadata {item!r}')
    return parts


def type_expr(annotation, metadata=(), models=None) -> str:
    """Go *typ literal for a Pydantic annotation. Constraints attach under Optional."""
    origin = typing.get_origin(annotation)
    args = typing.get_args(annotation)
    if origin is typing.Annotated:
        return type_expr(args[0], tuple(annotation.__metadata__) + tuple(metadata), models)
    if origin in (typing.Union, getattr(__import__('types'), 'UnionType')):
        inner = [a for a in args if a is not type(None)]
        if len(inner) != 1 or len(args) != 2:
            raise Unknown(f'union {annotation!r}')
        return f'&typ{{kind: kindOptional, elem: {type_expr(inner[0], metadata, models)}}}'
    parts = constraint_parts(metadata)
    extra = (', ' + ', '.join(parts)) if parts else ''
    if origin in (list, typing.List):
        return f'&typ{{kind: kindList, elem: {type_expr(args[0], (), models)}{extra}}}'
    if origin in (dict, typing.Dict):
        if args and args[0] is not str:
            raise Unknown(f'dict key {annotation!r}')
        value = 'nil' if not args or args[1] is typing.Any else type_expr(args[1], (), models)
        return f'&typ{{kind: kindDict, elem: {value}{extra}}}'
    if annotation is typing.Dict or annotation is dict:
        return f'&typ{{kind: kindDict{extra}}}'
    if origin is typing.Literal:
        values = []
        for a in args:
            if isinstance(a, bool) or not isinstance(a, (str, int)):
                raise Unknown(f'literal {a!r}')
            values.append(go_str(a) if isinstance(a, str) else f'int64({a})')
        return f'&typ{{kind: kindLiteral, lits: []any{{{", ".join(values)}}}{extra}}}'
    if origin is not None:
        raise Unknown(f'generic {annotation!r}')
    if annotation is typing.Any:
        return f'&typ{{kind: kindAny{extra}}}'
    if annotation is pydantic.AwareDatetime:
        return f'&typ{{kind: kindDatetime, aware: true{extra}}}'
    simple = {str: 'kindStr', int: 'kindInt', float: 'kindFloat', bool: 'kindBool', dt.datetime: 'kindDatetime'}
    if annotation in simple:
        return f'&typ{{kind: {simple[annotation]}{extra}}}'
    if isinstance(annotation, type) and issubclass(annotation, enum.Enum):
        if not issubclass(annotation, str):
            raise Unknown(f'non-str enum {annotation!r}')
        values = ', '.join(go_str(m.value) for m in annotation)
        missing = ''
        if '_missing_' in annotation.__dict__:
            # Only the shape ConversationSource has is ported: any other string is one member.
            probe = annotation._missing_('\x00convwire-probe')
            if probe is None or annotation._missing_(5) is not None or annotation._missing_('other\x00') is not probe:
                raise Unknown(f'{annotation.__name__}._missing_')
            missing = f', missing: {go_str(probe.value)}'
        return f'&typ{{kind: kindLiteral, enum: true, lits: []any{{{values}}}{missing}{extra}}}'
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        if models is not None:
            models.append(annotation)
        return f'&typ{{kind: kindModel, model: {go_str(annotation.__name__)}{extra}}}'
    raise Unknown(f'annotation {annotation!r}')


def hooks_of(model) -> list[str]:
    decorators = model.__pydantic_decorators__
    names = []
    for group in ('field_validators', 'model_validators', 'field_serializers', 'model_serializers'):
        names.extend(sorted(getattr(decorators, group)))
    for group in ('validators', 'root_validators', 'computed_fields'):
        if getattr(decorators, group):
            raise Unknown(f'{model.__name__} has {group}')
    if model.__init__ is not BaseModel.__init__:
        names.append('__init__')
    return names


def default_parts(info: FieldInfo) -> str:
    if info.default_factory is not None:
        value = info.default_factory()
        if isinstance(value, dt.datetime):
            return 'defNow: true'
        return f'def: {go_str(to_json(value).decode())}'
    if info.default is PydanticUndefined:
        return 'required: true'
    return f'def: {go_str(to_json(info.default).decode())}'


def schema_go() -> tuple[str, str]:
    seen, queue, out = set(), [Conversation], []
    while queue:
        model = queue.pop(0)
        if model in seen:
            continue
        seen.add(model)
        extra = model.model_config.get('extra')
        if extra not in (None, 'ignore', 'forbid'):
            raise Unknown(f'{model.__name__} extra={extra}')
        nested = []
        lines = []
        for name, info in model.model_fields.items():
            if info.alias or info.validation_alias or info.serialization_alias:
                raise Unknown(f'{model.__name__}.{name} alias')
            t = type_expr(info.annotation, tuple(info.metadata), nested)
            flags = [default_parts(info)]
            if info.exclude:
                flags.append('exclude: true')
            lines.append(f'\t\t\t{{name: {go_str(name)}, t: {t}, {", ".join(flags)}}},')
        queue.extend(nested)
        hooks = ', '.join(go_str(h) for h in hooks_of(model))
        out.append(
            f'\tcase {go_str(model.__name__)}:\n\t\treturn &model{{name: {go_str(model.__name__)}, '
            f'forbidExtra: {"true" if extra == "forbid" else "false"}, hooks: []string{{{hooks}}}, fields: []field{{\n'
            + '\n'.join(lines)
            + '\n\t\t}}'
        )
    emoji = '\n'.join(f'\tcase {go_str(k)}:\n\t\treturn {go_str(v)}' for k, v in CATEGORY_EMOJI.items())
    header = '// Code generated by testdata/oracle.py from backend/models on origin/main. DO NOT EDIT.\n\npackage convwire\n\n'
    first = (
        header
        + '// modelSchema is the Pydantic field table of one model reachable from Conversation.\n'
        + 'func modelSchema(name string) *model {\n\tif name == "Conversation" {\n\t\treturn conversationSchema()\n\t}\n'
        + '\treturn nestedSchema(name)\n}\n\n'
        + 'func conversationSchema() *model {\n'
        + '\n'.join(line[1:] for line in out[0].split('\n')[1:])
        + '\n}\n\n'
        + '// categoryEmoji is models.conversation_emoji.CATEGORY_EMOJI.\n'
        + 'func categoryEmoji(category string) string {\n\tswitch category {\n'
        + emoji
        + '\n\t}\n\treturn ""\n}\n\n'
        + f'const (\n\tdefaultEmoji = {go_str(DEFAULT_EMOJI)}\n\tneutralEmoji = {go_str(NEUTRAL_EMOJI)}\n)\n'
    )
    second = header + 'func nestedSchema(name string) *model {\n\tswitch name {\n' + '\n'.join(out[1:]) + '\n\t}\n\treturn nil\n}\n'
    return first, second


# ---------------------------------------------------------------- value encoding


def encode(value):
    """Firestore REST Value encoding, the tap format. Offsets ride in timestampValue."""
    if value is None:
        return {'nullValue': None}
    if isinstance(value, bool):
        return {'booleanValue': value}
    if isinstance(value, int):
        return {'integerValue': str(value)}
    if isinstance(value, float):
        if math.isnan(value):
            return {'doubleValue': 'NaN'}
        if math.isinf(value):
            return {'doubleValue': 'Infinity' if value > 0 else '-Infinity'}
        return {'doubleValue': value}
    if isinstance(value, str):
        return {'stringValue': value}
    if isinstance(value, bytes):
        return {'bytesValue': base64.b64encode(value).decode()}
    if isinstance(value, dt.datetime):
        if value.tzinfo is None:
            raise ValueError('naive datetime objects have no Go form; use a string')
        if isinstance(value, DatetimeWithNanoseconds) and value.nanosecond:
            frac = f'.{value.nanosecond:09d}'
        else:
            frac = f'.{value.microsecond:06d}' if value.microsecond else ''
        offset = value.utcoffset()
        if offset == dt.timedelta(0):
            zone = 'Z'
        else:
            minutes = int(offset.total_seconds()) // 60
            sign = '+' if minutes >= 0 else '-'
            zone = f'{sign}{abs(minutes) // 60:02d}:{abs(minutes) % 60:02d}'
        return {'timestampValue': value.strftime('%Y-%m-%dT%H:%M:%S') + frac + zone}
    if isinstance(value, dict):
        return {'mapValue': {'fields': {k: encode(v) for k, v in value.items()}}}
    if isinstance(value, list):
        return {'arrayValue': {'values': [encode(v) for v in value]}}
    raise TypeError(type(value))


# ---------------------------------------------------------------- FastAPI


app = FastAPI()
CURRENT: dict = {}


@app.get('/detail', response_model=Conversation)
def _detail():
    return CURRENT['rows'][0]


@app.get('/list', response_model=typing.List[Conversation])
def _list():
    return CURRENT['rows']


@app.get('/compact-list')
def _compact_list():
    # get_conversations with preserve_unknown (X-Omi-Home-List-Transcript: 1 and
    # OMI_INDEXED_LIST_READS_ENABLED on), routers/conversations.py: its marking loop, then its
    # JSONResponse of ConversationListRow dumps. Keep in step with that loop.
    rows = copy.deepcopy(CURRENT['rows'])
    for row in rows:
        if row.get('is_locked'):
            row.pop('home_list_transcript_evidence', None)
        elif 'transcript_segments' not in row:
            row['omit_unloaded_transcript'] = True
    return JSONResponse([ConversationListRow(**row).model_dump(mode='json') for row in rows])


client = TestClient(app)


def serve(kind: str, rows: list) -> dict:
    CURRENT['rows'] = rows
    try:
        response = client.get('/' + kind)
    except Exception as error:  # ResponseValidationError, PydanticSerializationError
        return {'error': type(error).__name__}
    assert response.status_code == 200, response.status_code
    return {'wire': response.content.decode('utf-8')}


def model_dump_agrees(kind: str, rows: list, wire: str) -> bool:
    """Whether Conversation(**row).model_dump(mode='json') equals the wire as values."""
    try:
        dumped = [Conversation(**row).model_dump(mode='json') for row in rows]
    except Exception:
        return False
    return (dumped[0] if kind == 'detail' else dumped) == json.loads(wire)


def main():
    from cases import CASES, refused  # noqa: PLC0415

    first, second = schema_go()
    (HERE.parent / 'schema_gen.go').write_text(first)
    (HERE.parent / 'schema_nested_gen.go').write_text(second)
    out = []
    names = set()
    for case in CASES:
        name, kind, rows = case['name'], case.get('kind', 'detail'), case['rows']
        assert name not in names, name
        names.add(name)
        encoded = [encode(row) for row in rows]
        result = serve(kind, rows)
        entry = {'name': name, 'kind': kind, 'rows': encoded, **result}
        if 'wire' in result and kind != 'compact-list':
            entry['model_dump_agrees'] = model_dump_agrees(kind, rows, result['wire'])
        if name in refused():
            entry['go_refuses'] = refused()[name]
        out.append(entry)
    lines = ',\n'.join(json.dumps(entry, ensure_ascii=False, separators=(',', ':')) for entry in out)
    (HERE / 'oracle.json').write_text('[\n' + lines + '\n]\n')
    errors = sum('error' in e for e in out)
    print(f'{len(out)} cases, {errors} Python errors, {sum(not e.get("model_dump_agrees", True) for e in out)} model_dump disagreements')


if __name__ == '__main__':
    sys.path.insert(0, str(HERE))
    sys.dont_write_bytecode = True
    main()
