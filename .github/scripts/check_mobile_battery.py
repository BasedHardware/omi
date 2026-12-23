#!/usr/bin/env python3
"""SCA-9455: static battery rules for the mobile app (app/lib).

Every locked-phone battery regression found on 2026-12-16 was a countable
excess that a lexical scan can see: a closure copied into a background worker
per save, a SHA-256 plus jsonEncode per lookup, a synchronous Documents scan on
the UI isolate, and periodic polls that kept running while the phone was locked.
The runtime proxy is app/test/perf/locked_minute_budget_test.dart; these rules
stop the same shapes before a test has to find them.

Rules (whole tree, not a diff ratchet):

  isolate-closure        A function literal, or a function value that is not a
                         top-level/static function or a qualified tear-off,
                         passed to offUiIsolate, Isolate.run, compute,
                         WalFileManager._sqliteIsolate or PersistentIsolate.request.
                         Sending a closure deep-copies everything it captures.
  ui-sync-file-io        A synchronous File/Directory call in app/lib/pages,
                         widgets, providers, ui, services/wals or
                         services/capture (the WAL and capture services run on
                         the UI isolate): it blocks frames. Worker-only files
                         are allowlisted by name.
  sqlite3-import         An import of package:sqlite3 outside the designated
                         worker files: the UI isolate never opens SQLite.
  proxy-hook-allowance   An `omi-perf-allow: proxy-hook-notify` comment. Those
                         exempt a root MultiProvider proxy hook from
                         check_mobile_ui_isolate.py's re-notify check; a root
                         hook that notifies on every upstream tick rebuilds
                         every listener (M7's 342 ms detail hang).
  periodic-without-pause A Timer.periodic or Stream.periodic whose field is not
                         cancelled by a lifecycle handler of its class
                         (didChangeAppLifecycleState, a method taking an
                         AppLifecycleState, an AppLifecycleListener), directly
                         or through one method: it keeps waking the locked
                         phone. Lexical only; the locked-minute budget test
                         proves the timers it runs actually stop.
  hot-path-work          jsonEncode, hashing or another banned call inside a
                         function annotated @hotPath (lib/utils/hot_path.dart).

Existing exceptions live in app/contracts/battery/lint-allowlist.json as
(rule, path, count, reason). A file may not exceed its count, and a count that
is no longer reached must be lowered, so the list only shrinks. Every
annotation listed under "hot_paths" there must still carry @hotPath.

Usage: check_mobile_battery.py [--root DIR] [--allowlist PATH] [--report]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

from check_mobile_ui_isolate import SYNC_IO_METHODS, _body_span, _classes, _declarations, _mask, _matching

ROOT = Path(__file__).resolve().parents[2]
ALLOWLIST = "app/contracts/battery/lint-allowlist.json"
APP_LIB = "app/lib/"
EXCLUDED_SUFFIXES = (".g.dart", ".gen.dart", ".freezed.dart", ".mocks.dart")
EXCLUDED_PREFIXES = ("app/lib/gen/", "app/lib/l10n/")

RULES = {
    "isolate-closure": "pass a top-level or static function and plain data (lists, maps, strings, numbers); "
    "a closure copies everything it captures on every call (#28814, #28876)",
    "ui-sync-file-io": "use the async File/Directory API, or move the scan into a service that runs it off the UI "
    "isolate (MobileBatchBuffer's launch scan froze the screen for 1.8 s)",
    "periodic-without-pause": "stop the timer in didChangeAppLifecycleState on paused/hidden and restart it on resume; "
    "a poll that keeps running while locked wakes the CPU and radio",
    "hot-path-work": "precompute or cache outside the per-packet/per-row path; jsonEncode or hashing per lookup "
    "cost 11-35% of CPU on a phone with 6,800 recordings",
    "sqlite3-import": "reach the WAL index through WalFileManager's worker isolates (persistent_isolate.dart); "
    "the UI isolate never opens SQLite",
    "proxy-hook-allowance": "return early from the proxy hook when the open item did not change; never exempt a "
    "root provider hook from the re-notify check",
}

UI_PATH = re.compile(r"^app/lib/(?:(?:pages|widgets|providers|ui|services/wals|services/capture)/.*|.*_provider\.dart)$")
SQLITE_IMPORT = re.compile(r"^\s*import\s+['\"]package:sqlite3/", re.M)
PROXY_ALLOWANCE = re.compile(r"omi-perf-allow:[^\n]*\bproxy-hook-notify\b")
SYNC_CALL = re.compile(rf"\.(?:{SYNC_IO_METHODS}|typeSync|isDirectorySync|isFileSync|isLinkSync|resolveSymbolicLinksSync)\s*\(")
# Three levels deep. Each item is one plain character or one shorter list, so no
# text has two parses and a list that never closes costs linear time, not a
# backtrack over every split of a long run.
TYPE_ARGS = r"<(?:[^<>()]|<(?:[^<>()]|<[^<>()]*>)*>)*>"
ISOLATE_CALL = re.compile(
    rf"(?<![\w.])(?P<name>offUiIsolate|Isolate\.run|compute|_sqliteIsolate)\s*(?:{TYPE_ARGS})?\s*\("
)
REQUEST_CALL = re.compile(rf"\.request\s*(?:{TYPE_ARGS})?\s*\(")
FUNCTION_LITERAL = re.compile(r"(?:^|[(,\[{:]\s*)(?:\w+\s+)?\([^()]*\)\s*(?:async\s*\*?\s*)?(?:=>|\{)")
PERIODIC = re.compile(r"(?<![\w.])(?:Timer|Stream)\.periodic\s*(?:<[^>()]*>)?\s*\(")
HOT_PATH = re.compile(r"@hotPath\b")
HOT_WORK = re.compile(
    r"\bjsonEncode\s*\(|\bjson\.encode\s*\(|\b(?:sha1|sha224|sha256|sha384|sha512|md5)\s*\.|\bHmac\s*\("
)
QUALIFIED_TEAROFF = re.compile(r"^[A-Za-z_]\w*\.[A-Za-z_]\w*$")


def _line(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _split_args(args: str) -> list[str]:
    """Top-level comma-separated arguments of a masked call's argument text."""
    parts, depth, start = [], 0, 0
    for index, char in enumerate(args):
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        elif char == "," and depth == 0:
            parts.append(args[start:index])
            start = index + 1
    parts.append(args[start:])
    return [part.strip() for part in parts if part.strip()]


def _sendable_function_name(masked: str, name: str) -> bool:
    """Whether [name] names a top-level or static function rather than a local value.

    A name this file declares only inside a body (a local variable, parameter or
    nested function) is a closure that may capture state. A name the file never
    declares is an imported top-level function.
    """
    escaped = re.escape(name)
    if re.search(rf"^[ \t]*static\b[^;={{\n]*\b{escaped}\s*(?:<[^>()]*>)?\s*\(", masked, re.M):
        return True
    declaration = re.compile(
        rf"(?:\b(?:final|var|late|const)\s+(?:[\w<>?,\[\] ]+\s+)?|\bFunction\s*\([^()]*\)\??\s+"
        rf"|\b(?:[A-Z]\w*|void|dynamic|bool|int|double|num)(?:<[^;{{}}()]*>)?\??\s+){escaped}\b",
    )
    declared = [m for m in declaration.finditer(masked)]
    if not declared:
        return True
    starts = [masked.rfind("\n", 0, m.start()) + 1 for m in declared]
    return any(not masked[start].isspace() for start in starts)


def _isolate_hits(masked: str) -> list[int]:
    hits = []
    calls = [(m, m.group("name")) for m in ISOLATE_CALL.finditer(masked)]
    if "PersistentIsolate" in masked:
        calls += [(m, "request") for m in REQUEST_CALL.finditer(masked)]
    for match, name in calls:
        open_paren = match.end() - 1
        close = _matching(masked, open_paren, "(", ")")
        args = masked[open_paren + 1 : close]
        if re.search(r"\b(?:Future|R|T|Object\?|void)\s+Function\s*\(", args):
            continue  # a declaration of the helper itself, not a call
        if FUNCTION_LITERAL.search(args):
            hits.append(match.start())
            continue
        positional = [arg for arg in _split_args(args) if not re.match(r"^\w+\s*:", arg)]
        if name in ("offUiIsolate", "Isolate.run", "compute") and positional:
            work = positional[0]
            if re.fullmatch(r"[A-Za-z_]\w*", work):
                if not _sendable_function_name(masked, work):
                    hits.append(match.start())
            elif not QUALIFIED_TEAROFF.fullmatch(work):
                hits.append(match.start())
    return hits


def _lifecycle_handlers(masked: str, start: int, end: int) -> list[str]:
    """Bodies in [start, end) that run on a lifecycle change: didChangeAppLifecycleState, any
    method taking an AppLifecycleState, and the arguments of an AppLifecycleListener."""
    bodies = []
    for name, a, b in _declarations(masked):
        if not start <= a < end:
            continue
        head = masked[max(start, masked.rfind("\n", 0, masked.rfind("(", 0, a)) + 1) : a]
        if name == "didChangeAppLifecycleState" or re.search(r"\(\s*AppLifecycleState\??\s+\w+\s*\)", head):
            bodies.append(masked[a:b])
    for listener in re.finditer(r"\bAppLifecycleListener\s*\(", masked[start:end]):
        open_paren = start + listener.end() - 1
        bodies.append(masked[open_paren : _matching(masked, open_paren, "(", ")")])
    return bodies


def _stopped_on_lifecycle(masked: str, start: int, end: int, timer: str) -> bool:
    """Whether a lifecycle handler in the class cancels [timer], directly or via one of its methods."""
    cancel = re.compile(rf"\b{re.escape(timer)}\s*\??\s*\.\s*cancel\s*\(")
    cancellers = {name for name, a, b in _declarations(masked) if start <= a < end and cancel.search(masked[a:b])}
    for body in _lifecycle_handlers(masked, start, end):
        if cancel.search(body) or any(re.search(rf"(?<![\w.]){re.escape(m)}\s*\(", body) for m in cancellers):
            return True
    return False


def _periodic_hits(masked: str) -> list[int]:
    """A periodic timer passes only when its class cancels the field holding it in a lifecycle
    handler. Checking the lifecycle inside the callback still wakes the phone every period."""
    classes = _classes(masked)
    hits = []
    for match in PERIODIC.finditer(masked):
        owners = [(a, b) for _, a, b in classes if a <= match.start() < b]
        if not owners:
            hits.append(match.start())
            continue
        start, end = min(owners, key=lambda span: span[1] - span[0])
        statement = max(masked.rfind(c, start, match.start()) for c in ";{}") + 1
        target = re.match(r"\s*(?:if\b[^;]*?\)\s*)?(?:this\.)?([A-Za-z_]\w*)\s*(?:\?\?)?=(?!=)", masked[statement : match.start()])
        if not target or not _stopped_on_lifecycle(masked, start, end, target.group(1)):
            hits.append(match.start())
    return hits


def hot_paths(masked: str) -> list[tuple[str, int, int]]:
    """(name, body start, body end) of each function annotated @hotPath."""
    spans = []
    for match in HOT_PATH.finditer(masked):
        for name in re.finditer(r"(?<![\w.])([A-Za-z_]\w*)\s*(?:<[^>()]*>)?\s*\(", masked[match.end() :]):
            close = _matching(masked, match.end() + name.end() - 1, "(", ")")
            span = _body_span(masked, close + 1)
            if span:
                spans.append((name.group(1), *span))
                break
    return spans


def _hot_hits(masked: str, banned_calls: list[str]) -> list[int]:
    banned = HOT_WORK.pattern
    if banned_calls:
        banned += "|" + "|".join(rf"(?<!\w){re.escape(call)}\s*\(" for call in banned_calls)
    pattern = re.compile(banned)
    hits = []
    for _, start, end in hot_paths(masked):
        hits += [start + m.start() for m in pattern.finditer(masked[start:end])]
    return hits


def find_hits(text: str, path: str, banned_calls: list[str] = ()) -> dict[str, list[int]]:
    """Rule id -> 1-based lines of each hit in [text] (repo path [path])."""
    masked = _mask(text)
    hits = {
        "isolate-closure": _isolate_hits(masked),
        "ui-sync-file-io": [m.start() for m in SYNC_CALL.finditer(masked)] if UI_PATH.match(path) else [],
        "periodic-without-pause": _periodic_hits(masked),
        "hot-path-work": _hot_hits(masked, list(banned_calls)),
        # Imports and allow comments are read from the raw text: the mask blanks strings and comments.
        "sqlite3-import": [m.start() for m in SQLITE_IMPORT.finditer(text)],
        "proxy-hook-allowance": [m.start() for m in PROXY_ALLOWANCE.finditer(text)],
    }
    return {rule: sorted(_line(text, offset) for offset in offsets) for rule, offsets in hits.items() if offsets}


def dart_sources(root: Path) -> dict[str, str]:
    sources = {}
    for file in sorted((root / APP_LIB).rglob("*.dart")):
        path = file.relative_to(root).as_posix()
        if path.endswith(EXCLUDED_SUFFIXES) or path.startswith(EXCLUDED_PREFIXES):
            continue
        sources[path] = file.read_text(encoding="utf-8", errors="replace")
    return sources


def check(sources: dict[str, str], allowlist: dict) -> tuple[list[str], Counter]:
    errors: list[str] = []
    allowed: dict[tuple[str, str], int] = {}
    for entry in allowlist.get("entries", []):
        rule, path, count = entry.get("rule"), entry.get("path"), entry.get("count")
        if rule not in RULES:
            errors.append(f"{ALLOWLIST}: unknown rule {rule!r} for {path}")
            continue
        if not isinstance(count, int) or count < 1:
            errors.append(f"{ALLOWLIST}: {rule} {path}: count must be a positive integer")
            continue
        if not str(entry.get("reason", "")).strip():
            errors.append(f"{ALLOWLIST}: {rule} {path}: every exception needs a reason")
        if (rule, path) in allowed:
            errors.append(f"{ALLOWLIST}: {rule} {path}: duplicate entry")
        allowed[(rule, path)] = count
    banned_calls = list(allowlist.get("hot_path_banned_calls", []))
    found: Counter = Counter()
    lines: dict[tuple[str, str], list[int]] = {}
    for path, text in sources.items():
        for rule, hit_lines in find_hits(text, path, banned_calls).items():
            found[(rule, path)] = len(hit_lines)
            lines[(rule, path)] = hit_lines
    for key in sorted(set(found) | set(allowed)):
        rule, path = key
        count, limit = found.get(key, 0), allowed.get(key, 0)
        if count > limit:
            where = ", ".join(f"line {line}" for line in lines[key])
            errors.append(
                f"{path}: {rule}: {count} hit(s) ({where}), allowlisted {limit}. Fix: {RULES[rule]}. "
                f"If this exception is reviewed and intended, raise its count in {ALLOWLIST} with a reason."
            )
        elif count < limit:
            errors.append(
                f"{path}: {rule}: allowlisted {limit} but only {count} remain; lower the count in {ALLOWLIST} "
                f"to {count}" + (" (remove the entry)" if count == 0 else "") + " so it cannot grow back."
            )
    for required in allowlist.get("hot_paths", []):
        path, _, name = required.partition(" ")
        text = sources.get(path)
        names = [n for n, _, _ in hot_paths(_mask(text))] if text is not None else []
        if name.rsplit(".", 1)[-1] not in names:
            errors.append(f"{path}: {name} must keep its @hotPath annotation ({ALLOWLIST} hot_paths)")
    return errors, found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--allowlist", default=ALLOWLIST)
    parser.add_argument("--report", action="store_true", help="print current counts as allowlist entries")
    args = parser.parse_args(argv)
    allowlist = json.loads((args.root / args.allowlist).read_text())
    sources = dart_sources(args.root)
    errors, found = check(sources, allowlist)
    if args.report:
        print(json.dumps([{"rule": r, "path": p, "count": c} for (r, p), c in sorted(found.items())], indent=2))
        return 0
    for error in errors:
        print(f"FAIL: {error}", file=sys.stderr)
    exceptions = sum(entry.get("count", 0) for entry in allowlist.get("entries", []))
    print(f"Mobile battery rules: {len(sources)} files, {exceptions} allowlisted exceptions, {len(errors)} errors")
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
