#!/usr/bin/env python3
"""Keep today's server working for the apps people already have.

    python backend/scripts/released_clients.py add v1.0.622+1942-ios-cm   # fetch the tag first
    python backend/scripts/released_clients.py check

``add`` reads one released app from its tag and writes ``backend/testing/released_clients/<tag>.txt``: the routes
it calls, the fields its parser cannot do without, the status words it knows, its live events and silent pushes.
A claim is kept only if that release's own server met it, so a misread of the source drops out by itself.
``check`` asks the same of today's checked-in API schema. ``backend/testing/released_clients/README.md`` explains
the format and what to do when it fails. No released source is stored.
"""

from __future__ import annotations

import argparse
import io
import json
import re
import subprocess
import sys
import tarfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SUMMARIES = ROOT / 'backend/testing/released_clients'
SPEC = 'docs/api-reference/app-client-openapi.json'
# Where the server names its live events and silent pushes.
EVENT_SOURCES = (
    'backend/models/message_event.py',
    'backend/routers/transcribe.py',
    'backend/routers/listen',
    'backend/utils/onboarding.py',
)
PUSH_SOURCES = ('backend/utils/notifications.py',)
APPS = {'phone': 'app/lib', 'mac': 'desktop/macos/Desktop/Sources', 'windows': 'desktop/windows/src'}
LIVE_FILES = ('message_event.dart', 'AppState+ListenEvents.swift', 'omiListen', 'liveMicSession')
GENERATED = ('/gen/', '/Generated/', '.generated.', '.test.', '/tests/', '__tests__')
VERBS = ('GET', 'POST', 'PUT', 'PATCH', 'DELETE')


@dataclass
class Shape:
    needs: set[str] = field(default_factory=set)
    words: dict[str, set[str]] = field(default_factory=dict)
    nested: dict[str, str] = field(default_factory=dict)


@dataclass
class Call:
    query: set[str] = field(default_factory=set)
    body: set[str] = field(default_factory=set)
    status: set[str] = field(default_factory=set)
    answers: set[str] = field(default_factory=set)


# ---------------------------------------------------------------- reading source


def kind_of(tag: str) -> str:
    return 'mac' if 'macos' in tag else 'windows' if 'windows' in tag else 'phone'


def read_tag(tag: str, *paths: str) -> dict[str, str]:
    """Text files of ``tag`` below ``paths``. A path the tag does not have is skipped."""
    listed = subprocess.run(['git', 'ls-tree', '--name-only', tag, *paths], cwd=ROOT, check=True, capture_output=True)
    present = listed.stdout.decode().split('\n')[:-1]
    archive = subprocess.run(['git', 'archive', tag, *present], cwd=ROOT, check=True, capture_output=True).stdout
    files: dict[str, str] = {}
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        for member in tar.getmembers():
            if member.name.endswith(('.dart', '.swift', '.ts', '.tsx', '.py', '.json')):
                handle = tar.extractfile(member)
                if handle is not None:
                    files[member.name] = handle.read().decode('utf-8', 'replace')
    return files


def balanced(text: str, start: int, opening: str = '{', closing: str = '}') -> str:
    """Text from `start` to the bracket that closes the first `opening` after it."""
    depth = 0
    for position in range(text.index(opening, start), len(text)):
        if text[position] == opening:
            depth += 1
        elif text[position] == closing:
            depth -= 1
            if depth == 0:
                return text[start : position + 1]
    return text[start:]


def normalise(raw: str) -> tuple[str, set[str]]:
    raw = re.sub(r'\\\((?:[^()]|\([^()]*\))*\)', '{}', raw)  # Swift \(x)
    raw = re.sub(r'\$\{[^}]*(?:\}|$)', '{}', raw)  # Dart and TypeScript ${x}
    raw = re.sub(r'\$\w+', '{}', raw)  # Dart $x
    path, _, query = raw.partition('?')
    path = re.sub(r'(?<=[^/}])\{\}$', '', path)  # a query string glued on as one value
    path = re.sub(r'\{[^}]*\}', '{}', path).rstrip('/.,;')
    return '/' + path, set(re.findall(r'(?:^|&)(\w+)=', query))


def blocks(text: str) -> list[str]:
    """Top-level functions and one-level-deep methods, cut at their closing line."""
    out: list[str] = []
    current: list[str] = []
    for line in text.split('\n'):
        current.append(line)
        if line in ('}', '  }', '};', '});'):
            out.append('\n'.join(current))
            current = []
    out.append('\n'.join(current))
    return out


def strip_comments(text: str) -> str:
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    return re.sub(r'(?m)(^|\s)//.*$', '', text)


# ---------------------------------------------------------------- shapes


def dart_shapes(files: dict[str, str]) -> dict[str, Shape]:
    shapes: dict[str, Shape] = {}
    for text in files.values():
        for match in re.finditer(r'factory (\w+)\.fromJson\(', text):
            body = balanced(text, match.end())
            shape = Shape()
            for line in body.split('\n'):
                key = re.search(r'_readField\(json, const \["(\w+)"', line)
                if not key:
                    continue
                if 'requiredField: true' in line and 'nullable: false' in line:
                    shape.needs.add(key.group(1))
                inner = re.search(r'(\w+)\.fromJson', line)
                if inner:
                    shape.nested[key.group(1)] = inner.group(1)
            if '_readField(' not in body:
                # Hand-written: a cast or parse with no null branch throws on a missing field.
                for hard in re.finditer(
                    r"(?:DateTime\.parse\(\s*json\['(\w+)'\]\s*(?:as String)?\)"
                    r"|\(?json\['(\w+)'\] as [\w<>, ]+(?![\w<>, ?])(?!\s*\?))",
                    body,
                ):
                    name = hard.group(1) or hard.group(2)
                    guarded = re.search(rf"json\['{name}'\]\s*(?:!=|==|\?\?|is )|containsKey\('{name}'\)", body)
                    if not guarded:
                        shape.needs.add(name)
            shapes[match.group(1)] = shape
    return shapes


def swift_shapes(files: dict[str, str]) -> dict[str, Shape]:
    enums: dict[str, set[str]] = {}
    bodies: dict[str, str] = {}
    for name, text in sorted(files.items(), key=lambda item: any(g in item[0] for g in GENERATED)):
        generated = 'OmiAPI.' if any(g in name for g in GENERATED) else ''
        for match in re.finditer(r'enum (\w+): String[^{]*(?:Codable|Decodable)[^{]*\{', text):
            body = balanced(text, match.start())
            if 'init(from' in body:
                continue  # it decides itself what an unknown word means
            words = set()
            for case in re.findall(r'(?m)^\s*case ([^:(\n]+)$', body):
                for part in case.split(','):
                    word, _, raw = part.partition('=')
                    words.add(raw.strip().strip('"') or word.strip().strip('`'))
            enums.setdefault(generated + match.group(1), words)
        for match in re.finditer(r'struct (\w+)(?:<[^>]*>)?\s*:[^{]*(?:Codable|Decodable)[^{]*\{', text):
            bodies.setdefault(generated + match.group(1), balanced(text, match.start()))
    shapes: dict[str, Shape] = {}
    for name, body in bodies.items():
        shape = Shape()
        keys: dict[str, str] = {}
        coding = re.search(r'enum CodingKeys[^{]*\{', body)
        if coding:
            for case in re.findall(r'(?m)^\s*case ([^\n]+)$', balanced(body, coding.start())):
                for part in case.split(','):
                    swift, _, raw = part.partition('=')
                    keys[swift.strip().strip('`')] = raw.strip().strip('"') or swift.strip().strip('`')
        prefix = 'OmiAPI.' if name.startswith('OmiAPI.') else ''

        def add(swift: str, kind: str, required: bool) -> None:
            if coding and swift not in keys:
                return
            wire = keys.get(swift, swift)
            if required:
                shape.needs.add(wire)
            base = kind.strip('[]?! ')
            for candidate in (prefix + base, base):
                if candidate in enums:
                    shape.words[wire] = enums[candidate]
                    break
                if candidate in bodies:
                    shape.nested[wire] = candidate
                    break

        decoder = re.search(r'init\(from \w+: (?:any )?Decoder\)[^{]*\{', body)
        if decoder:
            for hard in re.finditer(
                r'(try\?)?\s*(?:try)?\s*\w+\.(decode|decodeIfPresent)\(\s*([\w.\[\]]+)\.self,\s*forKey:\s*\.(\w+)\)([^\n]*)',
                balanced(body, decoder.start()),
            ):
                soft = hard.group(1) is not None or 'try?' in body[max(0, body.find(hard.group(0)) - 12) :][:14]
                if not soft:
                    add(hard.group(4), hard.group(3), hard.group(2) == 'decode')
        else:
            own = re.sub(r'(?s)(?:struct|enum|func|init)\b[^{]*\{.*?\n    \}', '', body[body.index('{') + 1 :])
            for prop in re.finditer(r'(?m)^\s*(?:public )?(let|var) (\w+): ([\w.\[\]?: ]+?)\s*(=.*|\{.*)?$', own):
                if prop.group(4):
                    continue
                kind = prop.group(3)
                add(prop.group(2), kind, not kind.endswith('?'))
        shapes[name] = shape
    return shapes


# ---------------------------------------------------------------- what an app calls


def method_near(block: str, start: int, end: int) -> str:
    before = block[max(0, start - 160) : start]
    verb = re.search(
        r'\b(get|post|put|patch|delete)\w*\s*(?:<[^()]*>)?\(\s*(?:\w+:\s*)?["\'`]?[^"\'`\n]*$', before, re.I
    )
    named = r'(?:method|httpMethod)\s*[:=]\s*["\'](\w+)'
    explicit = re.search(named, block[end : end + 700]) or re.search(named, before)
    found = verb or explicit
    return found.group(1).upper() if found else 'GET'


def calls_in(kind: str, files: dict[str, str], shapes: dict[str, Shape]) -> dict[tuple[str, str], Call]:
    """Every ``(path, method)`` the source names, with what the surrounding function sends and reads."""
    calls: dict[tuple[str, str], Call] = {}
    for name, text in files.items():
        if any(part in name for part in GENERATED) or not re.search(r'v\d+/', text):
            continue
        for block in blocks(strip_comments(text)):
            for literal in re.finditer(r'(["\'`])((?:(?!\1)[^\n\\]|\\.)*?)(?<![\w])/?(v\d+/(?:(?!\1)[^\n])*)\1', block):
                if literal.group(2) and not re.search(r'[Uu]rl|\$|\\\(|\+|^/$', literal.group(2)):
                    continue
                path, query = normalise(literal.group(3))
                call = calls.setdefault((path, method_near(block, literal.start(), literal.end())), Call())
                call.query |= query
                call.status |= set(re.findall(r'(?:statusCode|status|code)\s*[!=]==?\s*(2\d\d)\b', block))
                if kind == 'phone':
                    encoded = re.search(r'jsonEncode\(\s*\{', block[literal.start() :])
                    if encoded:
                        sent = balanced(block[literal.start() :], encoded.start())
                        call.body |= set(re.findall(r"'(\w+)'\s*:", sent))
                    named = re.findall(r'(\w+)\.fromJson\b', block)
                else:
                    named = re.findall(r'(?:->|let \w+:)\s*\[?([\w.]+)\]?', block)
                    named += re.findall(r'decode\(\s*\[?([\w.]+)\]?\.self', block)
                call.answers |= {each for each in named if each in shapes and claims(shapes[each], shapes)}
    return calls


def claims(shape: Shape, shapes: dict[str, Shape], prefix: str = '', depth: int = 0) -> list[str]:
    """``field`` must be there; ``field?=a|b`` may be absent but must be a known word; ``a.b`` is nested."""
    out = []
    for name in shape.needs | set(shape.words):
        words = shape.words.get(name)
        optional = '' if name in shape.needs else '?'
        out.append(prefix + name + optional + ('=' + '|'.join(sorted(words)) if words else ''))
    for name, inner in shape.nested.items():
        if inner in shapes and depth < 2:
            out += claims(shapes[inner], shapes, f'{prefix}{name}.', depth + 1)
    return sorted(out)


# ---------------------------------------------------------------- what a server promises


class Server:
    """One API schema, asked whether it meets an app's claims."""

    def __init__(self, spec: dict[str, Any]):
        self.spec = spec
        self.paths: dict[str, dict[str, Any]] = {}
        for path, item in spec['paths'].items():
            self.paths.setdefault(re.sub(r'\{[^}]*\}', '{}', path), {}).update(item)
        self.promised = cache(self._promised)

    def route(self, path: str, method: str) -> dict[str, Any] | None:
        return self.item(path).get(method.lower())

    def item(self, path: str) -> dict[str, Any]:
        """``path``'s operations. A literal in the app may fill a parameter of the server's path."""
        if path in self.paths:
            return self.paths[path]
        parts = path.split('/')
        for known, item in self.paths.items():
            theirs = known.split('/')
            if len(theirs) == len(parts) and all(a == b or b == '{}' for a, b in zip(parts, theirs)):
                return item
        return {}

    def resolve(self, schema: Any) -> dict[str, Any]:
        while isinstance(schema, dict) and '$ref' in schema:
            schema = self.spec['components']['schemas'][schema['$ref'].rsplit('/', 1)[-1]]
        return schema if isinstance(schema, dict) else {}

    def options(self, schema: Any) -> list[dict[str, Any]]:
        schema = self.resolve(schema)
        inner = [each for key in ('anyOf', 'oneOf', 'allOf') for each in schema.get(key, ())]
        return [option for each in inner for option in self.options(each)] if inner else [schema]

    def objects(self, schema: Any, depth: int = 0) -> Iterator[dict[str, Any]]:
        """The object schemas an answer holds, outermost first: an app may parse the envelope or its rows."""
        for option in self.options(schema):
            if 'items' in option:
                yield from self.objects(option['items'], depth)
            elif 'properties' in option:
                yield option
                if depth < 2:
                    for value in option['properties'].values():
                        yield from self.objects(value, depth + 1)

    def _promised(self, path: str, method: str) -> list[dict[str, Any]]:
        operation = self.route(path, method) or {}
        return [
            node
            for code, response in operation.get('responses', {}).items()
            if code.startswith('2')
            for media in response.get('content', {}).values()
            for node in self.objects(media.get('schema'))
        ]

    def codes(self, path: str, method: str) -> set[str]:
        return {code for code in (self.route(path, method) or {}).get('responses', {}) if code.startswith('2')}

    def demands(self, path: str, method: str) -> tuple[set[str], set[str]]:
        """Query names and body fields the route refuses to go without."""
        operation = self.route(path, method) or {}
        query = {p['name'] for p in operation.get('parameters', ()) if p.get('required') and p.get('in') == 'query'}
        body = [
            set(option.get('required', ()))
            for media in operation.get('requestBody', {}).get('content', {}).values()
            for option in self.options(media.get('schema'))
        ]
        return query, set.intersection(*body) if body else set()

    def broken_claim(self, path: str, method: str, wanted: tuple[str, ...]) -> str:
        """'' when one object of the answer meets every claim, else what the closest object breaks."""
        faults = [
            [fault for claim in wanted if (fault := self.fault(node, claim))] for node in self.promised(path, method)
        ]
        closest = min(faults, key=len, default=['the route no longer describes its answer'])
        return '; '.join(closest)

    def fault(self, node: dict[str, Any], claim: str) -> str:
        name, _, known = claim.partition('=')
        required, parents = not name.endswith('?'), [node]
        *outer, last = name.rstrip('?').split('.')
        for key in outer:
            values = [node['properties'][key] for node in parents if key in node.get('properties', {})]
            parents = [
                inner
                for value in values
                for option in self.options(value)
                for inner in (self.options(option['items']) if 'items' in option else [option])
                if 'properties' in inner
            ]
        for parent in parents:
            value = parent['properties'].get(last)
            if value is None:
                if required:
                    return f'{name} is gone'
                continue
            options = self.options(value)
            if required and last not in parent.get('required', ()) and 'default' not in value:
                return f'{name} may be left out'
            if required and any(option.get('type') == 'null' for option in options):
                return f'{name} may be null'
            if known:
                sent = {str(word) for option in options for word in option.get('enum', [option.get('const')]) if word}
                if not sent and any(option.get('type') == 'string' for option in options):
                    return f'{name.rstrip("?")} may be any word'
                if new := sent - set(known.split('|')):
                    return f'{name.rstrip("?")} has words this app cannot read: ' + ', '.join(sorted(new))
        return ''


# ---------------------------------------------------------------- summaries


def summarise(tag: str) -> str:
    kind = kind_of(tag)
    files = read_tag(tag, APPS[kind])
    then = Server(json.loads(read_tag(tag, SPEC)[SPEC]))
    shapes = {'phone': dart_shapes, 'mac': swift_shapes, 'windows': lambda _: {}}[kind](files)
    lines, read = [], {}
    merged: dict[tuple[str, str], Call] = {}
    for (path, method), call in calls_in(kind, files, shapes).items():
        served = [verb for verb in VERBS if then.route(path, verb)]
        if method not in served:
            if len(served) != 1:
                continue  # not an Omi app route, or a verb the source does not show
            [method] = served
        into = merged.setdefault((path, method), Call())
        for name in ('query', 'body', 'status', 'answers'):
            getattr(into, name).update(getattr(call, name))
    for (path, method), call in sorted(merged.items()):
        query, body = then.demands(path, method)
        parts = [f'{method} {path}']
        answers = []
        for name in sorted(call.answers):
            wanted = tuple(claims(shapes[name], shapes))
            if not then.broken_claim(path, method, wanted):
                answers.append(name)
                read[name] = wanted
        accepted = call.status if call.status & then.codes(path, method) else set()
        for label, values in (
            ('query', query | call.query),
            ('body', body | call.body),
            ('ok', accepted),
            ('reads', answers),
        ):
            if values:
                parts.append(f'{label}=' + ','.join(sorted(values)))
        lines.append('  '.join(parts))
    lines += [f'shape {name}: ' + ' '.join(wanted) for name, wanted in sorted(read.items())]
    named = {'live': set(), 'push': set()}
    for name, text in files.items():
        if any(part in name for part in LIVE_FILES):
            named['live'] |= set(re.findall(r'case ["\'](\w+)["\']', text))
        if kind == 'phone':
            named['push'] |= set(re.findall(r"(?:essageType|data\['type'\]) == '(\w+)'", text))
    for label, sources in (('live', EVENT_SOURCES), ('push', PUSH_SOURCES)):
        words = named[label] & quoted(read_tag(tag, *sources))
        if words:
            lines.append(f'{label} ' + ' '.join(sorted(words)))
    return '\n'.join(lines) + '\n'


def quoted(files: dict[str, str]) -> set[str]:
    return {word for text in files.values() for word in re.findall(r'["\'](\w+)["\']', text)}


def server_words(sources: tuple[str, ...]) -> set[str]:
    paths = [found for source in sources for found in [ROOT / source, *(ROOT / source).glob('**/*.py')]]
    return quoted({str(path): path.read_text() for path in paths if path.is_file()})


def problems(summary: str, today: Server, live: set[str], push: set[str]) -> list[str]:
    """What today's server breaks for one released app, one line each."""
    out = []
    lines = summary.splitlines()
    shapes = {}
    for line in lines:
        if line.startswith('shape '):
            name, _, wanted = line[6:].partition(': ')
            shapes[name] = tuple(wanted.split())
    for line in lines:
        head, _, rest = line.partition(' ')
        if head in ('live', 'push'):
            gone = set(rest.split()) - (live if head == 'live' else push)
            out += [f'{head} {word}: the server no longer sends it' for word in sorted(gone)]
        if head not in VERBS:
            continue
        path, *parts = rest.split('  ')
        has = {key: set(value.split(',')) for key, value in (part.split('=', 1) for part in parts)}
        if today.route(path, head) is None:
            out.append(f'{head} {path}: route is gone')
            continue
        query, body = today.demands(path, head)
        out += [f'{head} {path}: now requires query {name}' for name in sorted(query - has.get('query', set()))]
        out += [f'{head} {path}: now requires body {name}' for name in sorted(body - has.get('body', set()))]
        codes = '/'.join(sorted(today.codes(path, head))) or 'no success code'
        if 'ok' in has and not has['ok'] & today.codes(path, head):
            out.append(f'{head} {path}: answers {codes}, not a code this app accepts')
        for name in sorted(has.get('reads', ())):
            if fault := today.broken_claim(path, head, shapes[name]):
                out.append(f'{head} {path}: {name}: {fault}')
    return out


def check() -> list[str]:
    """Every break that ``accepted.json`` does not explain, and every explanation nothing needs any more."""
    today = Server(json.loads((ROOT / SPEC).read_text()))
    live, push = server_words(EVENT_SOURCES), server_words(PUSH_SOURCES)
    accepted: dict[str, str] = json.loads((SUMMARIES / 'accepted.json').read_text())
    found: dict[str, list[str]] = {}
    for path in sorted(SUMMARIES.glob('*.txt')):
        for problem in problems(path.read_text(), today, live, push):
            found.setdefault(problem, []).append(path.stem)
    out = [f'{problem}  [{", ".join(tags)}]' for problem, tags in found.items() if problem not in accepted]
    return out + [
        f'accepted.json explains a break nobody has: {problem}' for problem in accepted if problem not in found
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('add').add_argument('tag', nargs='+')
    commands.add_parser('check')
    args = parser.parse_args()
    if args.command == 'add':
        for tag in args.tag:
            path = SUMMARIES / f'{tag}.txt'
            path.write_text(summarise(tag))
            print(f'wrote {path.relative_to(ROOT)}')
    broken = check()
    print('\n'.join(broken) or 'today\'s server still works for every released app listed')
    return 1 if broken else 0


if __name__ == '__main__':
    sys.exit(main())
