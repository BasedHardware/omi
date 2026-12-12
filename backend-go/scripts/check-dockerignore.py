"""Catch excluded local COPY inputs before docker build (PR #28206)."""

import fnmatch
import json
import posixpath
import re
import shlex
import sys
from pathlib import Path


def sources(dockerfile):
    lines = dockerfile.read_text().splitlines()
    statement = ""
    for number, line in enumerate(lines, 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        statement += line
        if statement.endswith("\\"):
            statement = statement[:-1]
            continue
        match = re.match(r"(?i)^COPY\s+(.+)", statement)
        statement = ""
        if not match:
            continue
        args = match[1]
        flags = []
        while args.startswith("--"):
            flag, args = args.split(None, 1)
            flags.append(flag.partition("=")[0])
        if "--from" in flags:
            continue
        fields = json.loads(args) if args.startswith("[") else shlex.split(args)
        if len(fields) < 2:
            raise ValueError(f"{dockerfile}:{number}: malformed COPY")
        for source in fields[:-1]:
            yield number, posixpath.normpath("/" + source).lstrip("/") or "."


def matches(pattern, parts, exact):
    # A matching directory also matches its descendants. Only ** crosses '/'.
    if not pattern:
        return not exact or not parts
    if pattern[0] == "**":
        return any(matches(pattern[1:], parts[i:], exact) for i in range(len(parts) + 1))
    return bool(parts) and fnmatch.fnmatchcase(parts[0], pattern[0]) and matches(
        pattern[1:], parts[1:], exact
    )


def rules(ignore):
    for line in ignore.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line == ".":
            continue
        include = line.startswith("!")
        yield include, Path(line.removeprefix("!").strip("/")).parts


def allowed(path, patterns):
    # In a deny-all context require explicit coverage of each COPY source.
    # !cmd/ alone must not stand in for !cmd/pushd/ (PR #28206).
    explicit = (False, ("**",)) in patterns
    for include, pattern in reversed(patterns):
        if matches(pattern, path.parts, explicit and include):
            return include
    return True


def available(context, source, patterns):
    for path in context.glob(source):
        if not allowed(path.relative_to(context), patterns):
            continue
        if not path.is_dir():
            return True
        if any(
            item.is_file() and allowed(item.relative_to(context), patterns)
            for item in path.rglob("*")
        ):
            return True
    return False


def check(root):
    errors = 0
    patterns = list(rules(root / ".dockerignore"))
    for dockerfile in sorted(root.rglob("Dockerfile*")):
        if not dockerfile.is_file() or dockerfile.name.endswith(".dockerignore"):
            continue
        context = root
        active = patterns
        # listend also copies the Python model and builds from the repository root.
        if dockerfile == root / "Dockerfile.listend":
            context = root.parent
            active = list(rules(context / ".dockerignore"))
        for number, source in sources(dockerfile):
            if source == ".":
                continue
            if not available(context, source, active):
                print(
                    f"{dockerfile}:{number}: COPY {source} missing or excluded by "
                    f"{context / '.dockerignore'}",
                    file=sys.stderr,
                )
                errors += 1
    return int(errors != 0)


if __name__ == "__main__":
    sys.exit(check(Path(__file__).resolve().parents[1]))
