#!/usr/bin/env python3
"""Fast lexical web contracts; stdlib only, no build or dependency installation.

These are syntax tripwires, not a TypeScript type checker. Comments and string
contents are ignored except for module names, route literals and property keys.
Historical regressions: #22380, #22968, #22490. Test fixtures pin their bad code.
"""

import argparse
import os
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
RETIRED = {"chat", "recaps", "my-apps", "persona"}
SOURCE_SUFFIXES = {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"}
SKIP = {"node_modules", ".next", ".git", "dist", ".moonshine"}
# Approved shrinking debt: only raw headers, never getIdToken/Firestore.
HEADER_BASELINE = {"web/admin/app/(protected)/dashboard/chat-lab/page.tsx": 4}
# Server-to-server credentials, inspected on origin/main. No directory-wide lib exemption.
SERVER_HEADERS = {
    "lib/grafana-embed.ts",
    "lib/posthog.ts",
    "lib/llm-gateway.ts",
    "lib/services/provider-costs.ts",
    "lib/services/omi-api/client.ts",
    "lib/services/omi-api/omiApi.generated.ts",
    "lib/email/invite.ts",
    "lib/ops-jobs.ts",
    "lib/wall-posthog.ts",
    "lib/mobile-onboarding-funnel.ts",
    "jobs/omi-tv-rollup/writer.ts",
    "jobs/omi-tv-live/live.ts",
    "app/api/omi/stats/onboarding/posthog/route.ts",
    "app/api/omi/stats/profitability/route.ts",
    "app/api/omi/releases/route.ts",
    "app/api/omi/apps/[app_id]/update/route.ts",
}
LEX = re.compile(
    r"""(?P<comment>//[^\n]*|/\*[\s\S]*?\*/)|(?P<string>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`)|(?P<token>\.\.\.|===|==|=>|[\w$]+|[^\s])"""
)


def tokens(source):
    return [
        (m.group(), m.start(), m.lastgroup == "string")
        for m in LEX.finditer(source)
        if m.lastgroup != "comment"
    ]


def literal(token):
    return token[0][1:-1] if token[2] else token[0]


def imports(ts, module):
    for i, t in enumerate(ts):
        if not t[2] or literal(t) != module:
            continue
        before = [x[0] for x in ts[max(0, i - 2) : i]]
        if before[-1:] in (["from"], ["import"]) or before in (
            ["import", "("],
            ["require", "("],
        ):
            yield t[1]


def pairs(ts):
    stack, result = [], {}
    for i, (value, _, string) in enumerate(ts):
        if string:
            continue
        if value in ("{", "(", "["):
            stack.append(i)
        elif value in ("}", ")", "]") and stack:
            start = stack[-1]
            if {"{": "}", "(": ")", "[": "]"}[ts[start][0]] == value:
                stack.pop()
                result[start] = i
    return result


def code(ts):
    return " ".join("STRING" if t[2] else t[0] for t in ts)


def excluded_admin(path):
    return (
        path in ("hooks/useAuthToken.ts", "components/auth-provider.tsx")
        or path.startswith(("lib/firebase/", "app/login/"))
        or "__tests__" in Path(path).parts
        or ".test." in Path(path).name
    )


def check_source(path, source):
    """Return actionable diagnostics for a repository-relative source path."""
    ts = tokens(source)
    text = code(ts)
    errors = []

    def fail(rule, message, offset=0):
        errors.append(
            f"{path}:{source.count(chr(10), 0, offset) + 1}: {rule}: {message}"
        )

    if path.startswith("web/app/"):
        if path.startswith("web/app/src/app/") and any(
            part in RETIRED or Path(part).stem in RETIRED
            for part in path.split("/")[4:]
        ):
            fail("A", "retired route; use /home, /conversations or /connectors")
        # Route registration/redirect configuration, not legacy notification URL decoding.
        for i, t in enumerate(ts):
            if not t[2] or literal(t).split("/")[1:2] not in [[r] for r in RETIRED]:
                continue
            prev = [literal(x) for x in ts[max(0, i - 2) : i]]
            nxt = ts[i + 1][0] if i + 1 < len(ts) else ""
            if (
                prev in ([key, ":"] for key in ("source", "path", "from", "alias"))
                or prev in ([name, "("] for name in ("redirect", "rewrite", "alias"))
                or (nxt == ":" and not path.startswith("web/app/src/hooks/"))
                or (
                    prev in (["pathname", "==="], ["pathname", "=="])
                    and any(x[0] in ("redirect", "rewrite") for x in ts[i + 1 :])
                )
            ):
                fail(
                    "A",
                    "retired route alias/redirect; use /home, /conversations or /connectors",
                    t[1],
                )
        if path.startswith("web/app/src/"):
            for offset in imports(ts, "@tschk/moonshine-react"):
                fail(
                    "B",
                    "import the kernel @tschk/moonshine; see .github/agent-docs/web-app-signals.md",
                    offset,
                )

    if path.startswith("web/admin/"):
        relative = path[len("web/admin/") :]
        if not excluded_admin(relative):
            if re.search(r"\bgetIdToken\s*\(", text):
                fail("C", "use hooks/useAuthToken.ts instead of direct getIdToken()")
            for offset in imports(ts, "firebase/firestore"):
                fail("C", "Firestore belongs in lib/firebase/ or server APIs", offset)
            # Header keys count even if quoted, split across lines, or built before fetch().
            count = sum(
                literal(t).lower() == "authorization" and ts[i + 1][0] == ":"
                for i, t in enumerate(ts[:-1])
            )
            server = relative in SERVER_HEADERS
            client = any(t[2] and literal(t) == "use client" for t in ts[:2])
            if not server or client:
                expected = HEADER_BASELINE.get(path, 0)
                if count != expected:
                    fail(
                        "C",
                        f"raw Authorization headers: {count}, baseline: {expected}; use hooks/useAuthToken.ts; "
                        "reduce the baseline when existing calls are removed",
                    )

    if path.startswith("web/app/src/hooks/") and path.endswith(".ts"):
        matching = pairs(ts)
        for start, end in matching.items():
            if ts[start][0] != "{" or start == 0:
                continue
            # catch { ... } and catch (err) { ... }
            before = start - 1
            if ts[before][0] == ")":
                before = next((j - 1 for j, k in matching.items() if k == before), -1)
            if before < 0 or ts[before][0] != "catch":
                continue
            for obj_start, obj_end in matching.items():
                if start < obj_start < obj_end < end and ts[obj_start][0] == "{":
                    obj = code(ts[obj_start : obj_end + 1])
                    if re.search(r"\bcompleted\s*:\s*!", obj) and re.search(
                        r"\bcompleted_at\s*:\s*null\b", obj
                    ):
                        fail(
                            "D",
                            "restore the saved completion state/date, not an inverted guess (#22380)",
                            ts[obj_start][1],
                        )
            try_end = before - 1
            try_start = next((j for j, k in matching.items() if k == try_end), None)
            if try_start is None:
                continue
            # Only flag the batch itself or the saved deletedItems snapshot
            # from #22968. A separately collected subset can be safe to restore.
            batch = code(ts[try_start:try_end])
            if not re.search(r"\bPromise \. all \(", batch):
                continue
            whole = {"deletedItems"}
            whole.update(re.findall(r"\bPromise \. all \( ([\w$]+) \. map \(", batch))
            for restored in re.findall(
                r"\[ \.\.\. [\w$]+ , \.\.\. ([\w$]+) (?:, )?\]", code(ts[start:end])
            ):
                if restored in whole:
                    fail(
                        "D",
                        "restore only failed deletes after Promise.all, not the whole deleted array (#22968)",
                        ts[start][1],
                    )

    if path.startswith(("web/app/src/", "web/frontend/src/")):
        if re.search(
            r"\bgetTime\s*\(\s*\)\s*-\s*(?:24\s*\*\s*60\s*\*\s*60\s*\*\s*1000|86_400_000|86400000)\b",
            text,
        ):
            fail(
                "E",
                "use calendar-day arithmetic for yesterday; elapsed 24h crosses DST incorrectly (#22490)",
            )
    return errors


def scan(root):
    errors, seen = [], set()
    for area in ("web/app", "web/admin", "web/frontend/src"):
        base = root / area
        if not base.is_dir():
            errors.append(f"{area}: missing scan root")
            continue
        # Prune generated/dependency trees without walking their contents.
        for directory, dirs, files in os.walk(base):
            dirs[:] = sorted(d for d in dirs if d not in SKIP)
            for name in sorted(files):
                file = Path(directory) / name
                relative = file.relative_to(root).as_posix()
                seen.add(relative)
                if file.suffix in SOURCE_SUFFIXES:
                    errors.extend(
                        check_source(relative, file.read_text(encoding="utf-8"))
                    )
                elif relative.startswith("web/app/src/app/"):
                    errors.extend(check_source(relative, ""))
            if area == "web/app":
                relative = Path(directory).relative_to(root).as_posix()
                if (
                    relative.startswith("web/app/src/app/")
                    and Path(directory).name in RETIRED
                ):
                    errors.append(
                        f"{relative}: A: retired route; use /home, /conversations or /connectors"
                    )
    for path in HEADER_BASELINE.keys() - seen:
        errors.append(f"{path}: C: file removed; remove its raw-header baseline too")
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    errors = scan(args.root)
    for error in errors:
        print(error, file=sys.stderr)
    print(f"Web contracts: {len(errors)} errors")
    return bool(errors)


if __name__ == "__main__":
    raise SystemExit(main())
