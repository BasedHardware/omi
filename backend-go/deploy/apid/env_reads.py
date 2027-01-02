"""Which environment variables each apid unit can read, from the Go source alone.

cmd/apid is the only package that reads apid's environment (AGENTS.md), so a unit's variables are
the ones named in the functions its constructor reaches there, plus those named in a package that
cmd/apid hands an environment lookup to (`livepoll.New(..., os.LookupEnv)`).

The scan is an over-approximation: a name is counted when a reached function mentions it, whatever
branch it sits in. It never guesses. A constructor it cannot tie to a unit, a variable name built
at run time, or an environment API it does not know is an error that names the function, and the
answer goes in env_parity.json. No Go toolchain, network or cloud access.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
import json
from pathlib import Path
import re

MODULE = Path(__file__).resolve().parents[2]
APID = 'cmd/apid'
IMPORT_ROOT = 'github.com/BasedHardware/omi/backend-go/'
# cmd/apid/routes_test.go keeps this equal to the registry.
ROUTES = MODULE / APID / 'testdata/routes.jsonl'
ACTIVITY = MODULE / APID / 'python_activity.json'

NAME = re.compile(r'[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+')
STRING = re.compile(r'"((?:[^"\\\n]|\\.)*)"|`([^`]*)`')
# A comment, or a literal a comment marker may sit inside.
LEXEME = re.compile(r'//[^\n]*|/\*.*?\*/|"(?:[^"\\\n]|\\.)*"|`[^`]*`|\'(?:[^\'\\\n]|\\.)*\'', re.S)
LOOKUP = r'(?:os\.Getenv|os\.LookupEnv|\b(?:getenv|Getenv|lookup|env|optionalEnv))'
CALL = re.compile(LOOKUP + r'\(')
PASSED = re.compile(r'os\.(?:Getenv|LookupEnv)\b(?!\()|\b(?:getenv|lookup|env)\b(?=\s*[,)])')
UNKNOWN_API = re.compile(r'\b(?:os\.(?:Environ|ExpandEnv)|syscall\.(?:Getenv|Environ))\b')
WORD = re.compile(r'(?<![\w.])([A-Za-z_]\w*)')
MEMBER = re.compile(r'\b(\w+)\.(\w+)')
UNIT_NAME = re.compile(r'(?:apix\.Unit\{\s*Name:|\bu(?:nit)?\.Name =)\s*(?:"([^"]+)"|(?:\w+\.)?(\w+))')


class ScanError(ValueError):
    """The source has a shape the scan cannot answer for."""


@dataclass
class Package:
    path: str
    functions: dict = field(default_factory=dict)  # (receiver type or '', name) -> [(body, imports)]
    constants: dict = field(default_factory=dict)
    types: set = field(default_factory=set)
    imports: set = field(default_factory=set)  # every module package its files import


def _blank(match: re.Match) -> str:
    """A string literal with its content blanked, so braces and newlines in it do not parse."""
    return match[0][0] + ' ' * (len(match[0]) - 2) + match[0][-1]


@lru_cache(maxsize=None)
def package(path: str, module: Path = MODULE) -> Package:
    p = Package(path)
    for file in sorted((module / path).glob('*.go')):
        if file.name.endswith('_test.go'):
            continue
        text = LEXEME.sub(lambda m: ' ' if m[0].startswith('/') else m[0], file.read_text(encoding='utf-8'))
        imports = {}
        block = re.search(r'^import \((.*?)^\)|^import ([^\n(]+)$', text, re.S | re.M)
        for alias, target in re.findall(r'(?:(\w+)\s+)?"([^"]+)"', (block[1] or block[2]) if block else ''):
            if target.startswith(IMPORT_ROOT):
                imports[alias or target.rsplit('/', 1)[-1]] = target[len(IMPORT_ROOT) :]
        p.imports.update(imports.values())
        masked = STRING.sub(_blank, text)
        # gofmt puts a function's first line at column 0 and its closing brace alone on a line.
        for m in re.finditer(r'^func (?:\((?:\w+ )?\*?(\w+)\) )?(\w+)', masked, re.M):
            end = masked.index('\n', m.start())
            if masked[end - 1] != '}':
                end = masked.index('\n}\n', m.start()) + 2
            p.functions.setdefault((m[1] or '', m[2]), []).append((text[m.end() : end], imports))
        p.constants.update(re.findall(r'^\s*(?:const |var )?(\w+)\s*(?:string\s*)?= "([^"\n]*)"', text, re.M))
        p.types.update(re.findall(r'^type (\w+) ', text, re.M))
    return p


def _argument(body: str, start: int) -> str:
    """The text of a call's arguments, from just after its opening parenthesis."""
    depth = 1
    for i in range(start, len(body)):
        depth += {'(': 1, ')': -1}.get(body[i], 0)
        if not depth:
            return body[start:i]
    return body[start:]


def reads(roots: list, composed: dict, stop: frozenset = frozenset()) -> dict[str, set[str]]:
    """{variable: functions naming it} over everything reachable from `roots`, (package, function) pairs."""
    names: dict[str, set[str]] = {}
    seen = set(stop)
    pending = list(roots)
    while pending:
        node = pending.pop()
        if node in seen:
            continue
        seen.add(node)
        path, key = node
        p = package(path)
        for body, imports in p.functions.get(key, []):
            here = f'{path}:{key[1]}'
            found, follow = _body(p, body, imports, here, composed)
            for name in found:
                names.setdefault(name, set()).add(here)
            pending += follow
    return names


def _body(p: Package, body: str, imports: dict, here: str, composed: dict) -> tuple[set, list]:
    if UNKNOWN_API.search(body):
        raise ScanError(f'{here} reads the whole environment: name the variables it reads')
    code = STRING.sub('""', body)
    wiring = p.path.startswith(APID)
    found = {a or b for a, b in STRING.findall(body) if NAME.fullmatch(a or b)}
    indirect = PASSED.search(code) is not None
    for m in CALL.finditer(body):
        argument = _argument(body, m.end()).strip()
        if literal := re.fullmatch(r'"(\w+)"', argument):
            found.add(literal[1])  # ENVIRONMENT has no underscore
            continue
        indirect = True
        if '+' in argument and ' func' not in argument:
            if here not in composed:
                raise ScanError(
                    f'{here} builds a variable name ({argument}): list the names it can read '
                    'under "composed" in env_parity.json'
                )
            found.update(composed[here])
    follow = []
    for word in set(WORD.findall(code)):
        if NAME.fullmatch(p.constants.get(word, '')):
            found.add(p.constants[word])
        if ('', word) in p.functions:
            follow.append((p.path, ('', word)))
        if word in p.types and word not in ('batch', 'registry', 'UnitDescriptor', 'options'):
            follow += [(p.path, k) for k in p.functions if k[0] == word]
    for left, right in set(MEMBER.findall(code)):
        if left in imports:
            # Another package reads the environment only through a lookup it was given.
            if not (indirect or imports[left].startswith('cmd/')):
                continue
            q = package(imports[left])
            if NAME.fullmatch(q.constants.get(right, '')):
                found.add(q.constants[right])
            if ('', right) in q.functions:
                follow.append((q.path, ('', right)))
            elif right in q.types and PASSED.search(code) and f'{left}.{right}{{' in code:
                # A value built here may hold the lookup in a field.
                follow += [(q.path, k) for k in q.functions if k[0] == right]
        elif wiring:
            follow.append((p.path, ('batch', right)))
            # A method of a value from another package, handed the lookup: WithAudience(os.Getenv, 100).
            calls = (_argument(code, m.end()) for m in re.finditer(rf'\b{left}\.{right}\(', code))
            if left != 'b' and any(PASSED.fullmatch(a.strip()) for c in calls for a in c.split(',')):
                given = [(q, k) for q in sorted(p.imports) for k in package(q).functions if k[0] and k[1] == right]
                if not given:
                    raise ScanError(
                        f'{here} passes an environment lookup to {left}.{right}, which is not a method of a '
                        'package cmd/apid imports'
                    )
                follow += given
        else:
            follow += [(p.path, k) for k in p.functions if k[0] and k[1] == right]
    return found, [n for n in follow if n[1] in package(n[0]).functions]


def _declared_names(constructor: tuple) -> set[str]:
    """The unit names a constructor can return: the nearest `apix.Unit{Name: ...}` it reaches."""
    level, seen = [(APID, constructor)], set()
    while level:
        names, deeper = set(), []
        for path, key in level:
            if (path, key) in seen:
                continue
            seen.add((path, key))
            p = package(path)
            for body, imports in p.functions.get(key, []):
                hits = UNIT_NAME.findall(body)
                names |= {a or p.constants.get(b, b) for a, b in hits}
                if hits:
                    continue
                code = STRING.sub('""', body)
                for left, right in set(MEMBER.findall(code)):
                    if imports.get(left, '').startswith('internal/api/'):
                        deeper.append((imports[left], ('', right)))
                    elif path == APID:
                        deeper.append((path, ('batch', right)))
                deeper += [(path, ('', w)) for w in set(re.findall(r'(?<![\w.])(\w+)\(', code))]
        if names:
            return names
        level = deeper
    return set()


def routes() -> dict[str, str]:
    """{"METHOD /pattern": unit} for every route apid declares."""
    rows = (json.loads(line) for line in ROUTES.read_text(encoding='utf-8').splitlines() if line.strip())
    return {f"{r['method']} {r['path']}": r['unit'] for r in rows}


def recording_routes() -> dict[str, str]:
    """{"METHOD /pattern": auth dependency} for the routes on which Python records user activity."""
    rows = (json.loads(line) for line in ACTIVITY.read_text(encoding='utf-8').splitlines() if line.strip())
    return {f"{r['method']} {r['path']}": r['records'] for r in rows if r.get('records')}


def constructors(declared: dict[str, str]) -> dict[str, tuple]:
    """{unit: its constructor in cmd/apid}. `declared` names the ones the source does not show."""
    p = package(APID)
    ((body, _),) = p.functions['', 'registeredUnits']
    built = {('batch', n) for n in re.findall(r'\(\*batch\)\.(\w+)', body)}
    built |= {
        ('', n)
        for n in re.findall(r'(?<![\w.])(\w+)\(\)', body)
        if ('', n) in p.functions and '(*batch).' in p.functions['', n][0][0]
    }
    units, out = set(routes().values()), {}
    for constructor in sorted(built):
        method = constructor
        if not constructor[0]:
            method = ('batch', re.search(r'\(\*batch\)\.(\w+)', p.functions[constructor][0][0])[1])
        names = {u for u, name in declared.items() if name == method[1]} or _declared_names(method) & units
        if len(names) != 1:
            raise ScanError(
                f'cmd/apid registers {method[1]}, which declares {sorted(names) or "no known unit"}: name '
                'its unit under "constructors" in env_parity.json (new routes: update testdata/routes.jsonl)'
            )
        out[names.pop()] = method
    if missing := units - out.keys():
        raise ScanError(f'no constructor found for {sorted(missing)}: name it under "constructors" in env_parity.json')
    return out


def unit_reads(contract: dict) -> dict[str, dict[str, set[str]]]:
    """{unit: {variable: functions naming it}}; the unit '*' is what every process reads at boot."""
    p = package(APID)
    composed = contract['composed']
    registry = frozenset({(APID, ('', 'registeredUnits'))})
    built = constructors(contract['constructors'])
    out = {unit: reads([(APID, method)], composed, registry) for unit, method in built.items()}
    openers = {}
    for name, units in contract['openers'].items():
        key = ('batch', name) if ('batch', name) in p.functions else ('', name)
        if key not in p.functions or set(units) - built.keys():
            raise ScanError(f'env_parity.json openers.{name} names a function or unit cmd/apid does not have')
        openers[APID, key] = units
    out['*'] = reads([(APID, ('batch', 'server'))], composed, registry | openers.keys())
    for opener, units in openers.items():
        # Another opener it calls has its own entry.
        opened = reads([opener], composed, registry | openers.keys() - {opener})
        for unit in units:
            for name, where in opened.items():
                out[unit].setdefault(name, set()).update(where)
    for name, units in contract['scoped'].items():
        if name not in out['*'] or set(units) - built.keys():
            raise ScanError(f'env_parity.json scoped.{name} names a variable or unit the boot path does not have')
        where = out['*'].pop(name)
        for unit in units:
            out[unit].setdefault(name, set()).update(where)
    return out
