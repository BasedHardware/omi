"""The public developer pages must match the code that serves them.

People copy requests, answers and decoder settings from these pages, so a field the
API does not have, or a wrong frame size, breaks what they build.
"""

import ast
import copy
import json
import re
import shlex
import textwrap
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterator, NamedTuple
from urllib.parse import parse_qsl, urlsplit

import jsonschema
import pytest

from scripts.export_openapi import DEFAULT_INTEGRATION_PUBLIC_SPEC_PATH, DEFAULT_SPEC_PATH

ROOT = Path(__file__).resolve().parents[3]
DOCS = ROOT / 'docs' / 'doc' / 'developer'
API_PAGES = sorted([*(DOCS / 'api').glob('*.mdx'), DOCS / 'apps' / 'Import.mdx'])
HOST = 'https://api.omi.me'
VERBS = 'GET|POST|PUT|PATCH|DELETE'
# Stands for a value the page computes at run time, such as an f-string id or a timestamp.
RUNTIME = '\x00runtime'


class Operation(NamedTuple):
    method: str
    path: str
    spec: dict[str, Any]
    definition: dict[str, Any]


class Request(NamedTuple):
    method: str
    url: str
    query: tuple[str, ...]
    body: Any


def _closed(schema: Any) -> Any:
    """Forbid fields the schema does not declare, so an invented field fails."""
    if isinstance(schema, dict):
        schema = {key: _closed(value) for key, value in schema.items()}
        if isinstance(schema.get('properties'), dict):
            schema.setdefault('additionalProperties', False)
        return schema
    return [_closed(item) for item in schema] if isinstance(schema, list) else schema


@lru_cache(maxsize=None)
def _operations() -> tuple[Operation, ...]:
    found = []
    for path in (DEFAULT_SPEC_PATH, DEFAULT_INTEGRATION_PUBLIC_SPEC_PATH):
        spec = json.loads(path.read_text(encoding='utf-8'))
        spec['components']['schemas'] = _closed(spec['components']['schemas'])
        for route, methods in spec['paths'].items():
            found += [Operation(method.upper(), route, spec, item) for method, item in methods.items()]
    # Literal paths win over templated ones: /memories/batch is not /memories/{memory_id}.
    return tuple(sorted(found, key=lambda op: op.path.count('{')))


def _operation(method: str, url: str) -> Operation:
    parts = urlsplit(url.removeprefix(HOST)).path.split('/')
    for op in _operations():
        wanted = op.path.split('/')
        if (
            op.method == method
            and len(parts) == len(wanted)
            and all(b.startswith('{') or a == b for a, b in zip(parts, wanted))
        ):
            return op
    raise AssertionError(f'{method} {url} is not in the exported API schemas')


def _check(value: Any, schema: dict[str, Any], op: Operation) -> None:
    validator = jsonschema.Draft202012Validator({**copy.copy(schema), 'components': op.spec['components']})
    errors = [
        f'{"/".join(map(str, error.absolute_path)) or "body"}: {error.message}'
        for error in validator.iter_errors(value)
        if error.instance != RUNTIME
    ]
    assert not errors, f'{op.method} {op.path}: {errors}'


def _json_schema(content: dict[str, Any]) -> dict[str, Any]:
    return content['content']['application/json']['schema']


def _check_request(request: Request) -> None:
    op = _operation(request.method, request.url)
    names = {p['name'] for p in op.definition.get('parameters', []) if p['in'] == 'query'}
    assert set(request.query) <= names, f'{op.method} {op.path}: unknown query parameters {set(request.query) - names}'
    if 'requestBody' in op.definition:
        assert request.body is not None, f'{op.method} {op.path}: the example sends no body'
        _check(request.body, _json_schema(op.definition['requestBody']), op)
    else:
        assert request.body is None, f'{op.method} {op.path}: takes no body'


def _request(method: str, url: str, body: Any = None, params: Any = None) -> Request:
    query = [name for name, _ in parse_qsl(urlsplit(url).query, keep_blank_values=True)]
    return Request(method, url, (*query, *(params or {})), body)


def _curl_requests(code: str) -> Iterator[Request]:
    words = shlex.split(code.replace('\\\n', ' '), comments=True)
    for start in [i for i, word in enumerate(words) if word == 'curl']:
        options = words[start + 1 :]
        url = next(word for word in options if word.startswith('https://'))
        if not url.startswith(f'{HOST}/'):
            continue
        body = options[options.index('-d') + 1] if '-d' in options else None
        method = options[options.index('-X') + 1] if '-X' in options else 'GET'
        yield _request(method, url, json.loads(body) if body is not None else None)


def _python_value(node: ast.AST) -> Any:
    if isinstance(node, ast.Dict):
        return {_python_value(key): _python_value(value) for key, value in zip(node.keys, node.values) if key}
    if isinstance(node, ast.List):
        return [_python_value(item) for item in node.elts]
    if isinstance(node, ast.JoinedStr):
        return ''.join(part.value if isinstance(part, ast.Constant) else '{}' for part in node.values)
    try:
        return ast.literal_eval(node)
    except ValueError:
        return RUNTIME


def _python_requests(code: str) -> Iterator[Request]:
    for node in ast.walk(ast.parse(code)):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == 'requests'
        ):
            options = {item.arg: _python_value(item.value) for item in node.keywords}
            yield _request(
                node.func.attr.upper(), _python_value(node.args[0]), options.get('json'), options.get('params')
            )


def _javascript_value(source: str) -> Any:
    """Read the object literal at the start of `source` (JavaScript, not JSON)."""
    tokens = re.findall(r'"(?:\\.|[^"\\])*"|[{}\[\],:]|[^{}\[\],:"\s][^{}\[\],:"\n]*', source)
    out: list[str] = []
    depth = 0
    for index, token in enumerate(tokens):
        if token in '}]' and out[-1] == ',':
            out.pop()
        is_key = tokens[index + 1 : index + 2] == [':']
        if out[-1:] and out[-1] in '{,' and depth == 1 and not is_key and token not in '{}[],:':
            out += [json.dumps(token.strip()), ':']  # `{ name }` is short for `{ name: name }`
        literal = token[0] == '"' or token in '{}[],:' or re.fullmatch(r'true|false|null|-?\d+(\.\d+)?', token.strip())
        out.append(token.strip() if literal else json.dumps(token.strip() if is_key else RUNTIME))
        depth += (token in '{[') - (token in '}]')
        if depth == 0:
            break
    return json.loads(''.join(out))


def _javascript_requests(code: str) -> Iterator[Request]:
    for call in code.split('fetch(')[1:]:
        url = re.match(r'\s*(["`])(.+?)\1', call)
        assert url, f'cannot read the fetch URL in: {call[:80]}'
        method = re.search(rf'method: "({VERBS})"', call)
        body = call.partition('JSON.stringify(')[2]
        yield _request(
            method.group(1) if method else 'GET',
            re.sub(r'\$\{.*?\}', '{}', url.group(2)),
            _javascript_value(body) if method and body.startswith('{') else None,
        )


REQUESTS = {'bash': _curl_requests, 'python': _python_requests, 'javascript': _javascript_requests}


def _check_page(text: str) -> int:
    """Check every example on one page and return how many there were."""
    op: Operation | None = None
    is_request = False
    checked = 0
    for match in re.finditer(r'^([ ]*)```(\w*)[^\n]*\n(.*?)^\1```|^[^\n]*$', text, re.M | re.S):
        line, language, code = match.group(0), match.group(2), match.group(3)
        if code is None or not language:
            for named in re.finditer(rf'\b({VERBS})\b(?:[`| ]|</code>)+(?:{HOST})?(/v\d+/[^\s"?`<]+)', line):
                mentioned = _operation(*named.groups())
                checked += 1
                # A card, a code block, an endpoint table or an opening sentence names the
                # endpoint of the examples below it.
                if '<Card' in line or code is not None or '` | `/' in line or line.startswith(f'`{named.group(1)}'):
                    op = mentioned
            label = re.match(r'\s*(?:#+ |<Accordion title="|\*\*)(?:Example: )?(Request|Response|Success)', line)
            if label:
                is_request = label.group(1) == 'Request'
            continue
        code = textwrap.dedent(code)
        if language in REQUESTS:
            for request in REQUESTS[language](code):
                _check_request(request)
                checked += 1
        elif language == 'json':
            value = json.loads(code)
            if isinstance(value, dict) and set(value) == {'detail'}:
                continue  # an error answer; the schemas do not describe those
            assert op, 'a JSON example comes before any endpoint'
            if is_request:
                _check(value, _json_schema(op.definition['requestBody']), op)
            else:
                success = next(item for status, item in op.definition['responses'].items() if status[0] == '2')
                _check(value, _json_schema(success), op)
            checked += 1
    return checked


@pytest.mark.parametrize('page', API_PAGES, ids=lambda page: page.stem)
def test_api_page_examples_match_the_exported_schemas(page):
    _check_page(page.read_text(encoding='utf-8'))


def test_the_page_reader_sees_every_language():
    counts = {page.stem: _check_page(page.read_text(encoding='utf-8')) for page in API_PAGES}
    assert counts['conversations'] > 30 and counts['memories'] > 20 and counts['Import'] > 15, counts


@pytest.mark.parametrize(
    'example',
    [
        '```json\n[{"id": "f", "name": "Work", "category_mapping": "work"}]\n```',
        '```bash\ncurl -H "A: b" "https://api.omi.me/v1/dev/user/folders?colour=red"\n```',
        '```python\nrequests.post("https://api.omi.me/v1/dev/user/memories", json={"text": "x"})\n```',
        '```javascript\nfetch("https://api.omi.me/v1/dev/user/memories", {method: "POST", '
        'body: JSON.stringify({content: 5})})\n```',
        '```javascript\nfetch("https://api.omi.me/v1/dev/user/folder")\n```',
    ],
)
def test_a_wrong_example_is_caught(example):
    with pytest.raises(AssertionError):
        _check_page(f'<Card title="GET /v1/dev/user/folders">\n{example}\n')


def _read(path: str) -> str:
    return (ROOT / path).read_text(encoding='utf-8')


def _define(text: str, name: str) -> str:
    match = re.search(rf'^(?:#define {name}\s+|{name}=)"?([^"\n]*?)"?\s*(?://.*)?$', text, re.M)
    assert match, f'{name} not found'
    return match.group(1)


def test_protocol_page_codecs_match_firmware_and_app():
    page = _read('docs/doc/developer/Protocol.mdx')
    rows = re.findall(r'^\| `(\d+)` \| ([\w-]+) \| (\d+) kHz \| (\d+)-bit mono \| (\d+)', page, re.M)
    codecs = {int(number): (name, int(rate), int(bits), int(samples)) for number, name, rate, bits, samples in rows}
    assert set(codecs) == {0, 1, 10, 11, 20, 21}

    for config in ('omi/firmware/omi/src/lib/core/config.h', 'omi/firmware/devkit/src/config.h'):
        text = _read(config)
        documented = codecs.get(int(_define(text, 'CODEC_ID')))
        assert documented == ('Opus', 16, 16, int(_define(text, 'CODEC_PACKAGE_SAMPLES'))), config

    app = _read('app/lib/services/devices/connectors/device_connection.dart')
    names = {int(number): name for number, name in re.findall(r'case (\d+):\s*return BleAudioCodec\.(\w+);', app)}
    schema = _read('app/lib/backend/schema/bt_device/bt_device.dart')
    sizes = re.search(
        r'int getFrameSize\(\) \{\s*return this == BleAudioCodec\.(\w+) \? (\d+) : (\d+);',
        schema,
    )
    depth_switch = schema.partition('int mapCodecToBitDepth(')[2].partition('\n}')[0]
    depths = {name: int(bits) for name, bits in re.findall(r'case BleAudioCodec\.(\w+):\s*return (\d+);', depth_switch)}
    assert names and sizes and depths

    # The firmware that sent these is only in the Git history (firmware/firmware_v1.0/src at
    # 9997bdcde3): PCM is two bytes per sample and mu-law one.
    assert {number: codecs[number][2] for number in (0, 1, 10, 11)} == {0: 16, 1: 16, 10: 8, 11: 8}
    # At 8 kHz a 10 ms frame is 80 samples: that firmware drops every other one of its 160.
    assert codecs[11] == ('Mu-law', 8, 8, 80)
    # The app reads codec 1 differently from that firmware, and the page has to say so. If the
    # app changes, change the warning too.
    assert codecs[1] == ('PCM', 8, 16, 80)
    assert depths[names.pop(1)] == 8
    assert 'Codec `1`: the firmware and the apps disagree' in page

    assert set(names) == {20, 21}
    for number, name in names.items():
        size = int(sizes.group(2) if name == sizes.group(1) else sizes.group(3))
        assert codecs[number][2:] == (depths[name], size), number


def test_protocol_page_uuids_match_firmware_and_app():
    page = set(
        re.findall(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', _read('docs/doc/developer/Protocol.mdx').lower())
    )
    app = _read('app/lib/services/devices/models.dart')
    wanted = {
        re.search(rf"\b{name} = '([^']+)'", app).group(1)
        for name in ('omiServiceUuid', 'audioDataStreamCharacteristicUuid', 'audioCodecCharacteristicUuid')
    }
    assert page == wanted

    for transport in ('omi/firmware/omi/src/lib/core/transport.c', 'omi/firmware/devkit/src/transport.c'):
        encoded = re.findall(r'BT_UUID_128_ENCODE\(([^)]+)\)', _read(transport))
        firmware = {'-'.join(part.strip()[2:] for part in item.split(',')).lower() for item in encoded}
        assert page <= firmware, transport


def test_protocol_page_device_information_matches_firmware():
    rows = {
        cells[1]: [cell.strip('"') for cell in cells[3:5]]
        for line in _read('docs/doc/developer/Protocol.mdx').splitlines()
        if len(cells := [cell.strip() for cell in line.split('|')]) == 6
    }
    configs = [
        _read('omi/firmware/omi/omi.conf'),
        _read('omi/firmware/devkit/prj_xiao_ble_sense_devkitv2-adafruit.conf'),
    ]
    assert rows['Model Number'] == [_define(text, 'CONFIG_BT_DIS_MODEL') for text in configs]
    assert rows['Hardware Revision'] == [_define(text, 'CONFIG_BT_DIS_HW_REV_STR') for text in configs]
    assert rows['Manufacturer Name'] == [_define(text, 'CONFIG_BT_DIS_MANUF') for text in configs]
