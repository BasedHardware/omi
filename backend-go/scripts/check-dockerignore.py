"""Catch excluded local COPY and ADD inputs before docker build (PR #28206)."""

import fnmatch
import json
import posixpath
import re
import shlex
import sys
from pathlib import Path


def statements(dockerfile):
    lines = dockerfile.read_text().splitlines()
    statement = ""
    for number, line in enumerate(lines, 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        statement += line
        if statement.endswith("\\"):
            statement = statement[:-1] + " "
            continue
        yield number, statement
        statement = ""


def parse_copy(dockerfile, number, statement):
    match = re.match(r"(?i)^(COPY|ADD)\s+(.+)", statement)
    if not match:
        return None
    instruction = match[1].upper()
    args = match[2]
    flags = []
    while args.startswith("--"):
        flag, args = args.split(None, 1)
        flags.append(flag.partition("=")[0])
    if "--from" in flags:
        return None
    fields = json.loads(args) if args.startswith("[") else shlex.split(args)
    if len(fields) < 2:
        raise ValueError(f"{dockerfile}:{number}: malformed {instruction}")
    items = []
    for source in fields[:-1]:
        if instruction == "ADD" and re.match(
            r"^(?:(?:https?|git|ssh)://|git@[^/:]+:)", source
        ):
            continue
        items.append(posixpath.normpath("/" + source).lstrip("/") or ".")
    return instruction, items


def sources(dockerfile):
    for number, statement in statements(dockerfile):
        parsed = parse_copy(dockerfile, number, statement)
        if not parsed:
            continue
        instruction, items = parsed
        for source in items:
            yield number, instruction, source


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
    # In a deny-all context require explicit coverage of each local source.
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


def uncopied_imports(root, context, copied, packages=None):
    # COPY cmd/apid does not bring the cmd/internal packages it imports.
    module = re.search(r"(?m)^module\s+(\S+)", (root / "go.mod").read_text())
    if not module:
        return
    imports = re.compile(r'(?m)^\s*(?:import\s+)?(?:[\w.]+\s+)?"' + re.escape(module[1]) + r'/([^"]+)"')
    copied = [context / source for source in copied]
    if packages is None:
        commands = root / "cmd"
        pending = sorted(path for path in copied if path.parent == commands and path.is_dir())
    else:
        pending = []
        for path in sorted(packages):
            if path.is_dir():
                if not any(path.is_relative_to(entry) for entry in copied):
                    yield path.relative_to(root), str(path.relative_to(root))
                pending.append(path)
    seen = set(pending)
    while pending:
        package = pending.pop()
        for file in sorted(package.glob("*.go")):
            if file.name.endswith("_test.go"):
                continue
            for name in imports.findall(file.read_text()):
                target = root / name
                if target in seen:
                    continue
                seen.add(target)
                pending.append(target)
                if not any(target.is_relative_to(path) for path in copied):
                    yield file.relative_to(root), name


def uncopied_before_build(dockerfile, root, context):
    stage_copied = []
    for number, statement in statements(dockerfile):
        if re.match(r"(?i)^FROM\s+", statement):
            stage_copied = []
            continue
        parsed = parse_copy(dockerfile, number, statement)
        if parsed:
            stage_copied.extend(parsed[1])
            continue
        run_match = re.match(r"(?i)^RUN\s+(.+)", statement)
        if not run_match or not re.search(r"\bgo\s+build\b", run_match[1]):
            continue
        targets = [
            root / posixpath.normpath(token).lstrip("./")
            for token in re.findall(r'(?:^|\s)(\.?/?cmd/[A-Za-z0-9_./-]+)', run_match[1])
        ]
        if not targets:
            continue
        for file, name in uncopied_imports(root, context, stage_copied, packages=targets):
            yield number, file, name


def check(root):
    errors = 0
    for dockerfile in sorted(root.rglob("Dockerfile*")):
        if not dockerfile.is_file() or dockerfile.name.endswith(".dockerignore"):
            continue
        context = root
        # listend also copies the Python model and builds from the repository root.
        if dockerfile == root / "Dockerfile.listend":
            context = root.parent
        ignore = dockerfile.with_name(dockerfile.name + ".dockerignore")
        if not ignore.exists():
            ignore = context / ".dockerignore"
        active = list(rules(ignore)) if ignore.exists() else []
        copied = []
        for number, instruction, source in sources(dockerfile):
            copied.append(source)
            if source == ".":
                continue
            if not available(context, source, active):
                print(
                    f"{dockerfile}:{number}: {instruction} {source} missing or excluded by {ignore}",
                    file=sys.stderr,
                )
                errors += 1
        seen_uncopied = set()
        for file, name in uncopied_imports(root, context, copied):
            seen_uncopied.add((file, name))
            print(f"{dockerfile}: {file} imports {name}, which no COPY provides", file=sys.stderr)
            errors += 1
        for number, file, name in uncopied_before_build(dockerfile, root, context):
            if (file, name) in seen_uncopied:
                continue
            print(
                f"{dockerfile}:{number}: {file} imports {name}, which is not copied before go build",
                file=sys.stderr,
            )
            errors += 1
    return int(errors != 0)


if __name__ == "__main__":
    sys.exit(check(Path(__file__).resolve().parents[1]))
