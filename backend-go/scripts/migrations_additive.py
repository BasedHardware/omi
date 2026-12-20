#!/usr/bin/env python3
"""migrations_additive.py BASE: refuse a new Go migration that is not provably additive unless deploy-approved.

Ruling (David, 2026-12-20, ANX ev_e278407d08dca124e343212db88251e8): a migration that this classifier proves
additive merges and deploys with no per-change approval. Additive means only:

- ``CREATE TABLE`` of a new table (no ``REFERENCES``, ``AS``, ``PARTITION`` or ``INHERITS``);
- ``ALTER TABLE ... ADD [COLUMN]`` of a nullable column with no ``DEFAULT`` and no constraint;
- ``CREATE [UNIQUE] INDEX CONCURRENTLY``, or a plain ``CREATE INDEX`` on a table created earlier in the same file.

Every other statement, and anything this reader cannot tokenize (block comments, dollar quoting), is not
additive. The file must also sort after every migration in its directory at BASE: a new 015 below an applied
016 is not additive. Anything else needs the ``deploy-approved`` label, which approves the file's content hash
(sha256 of its bytes); the deployer holds the same rule (omi-workspace infra/deployer/migration_classifier.py,
keep the two in step).

On a pull request the label is read live from the API, so re-running the check after the label is added
passes. Before a pull request exists (local pre-push) it only warns, so the branch can still be pushed to ask
for approval. Push and merge-queue runs skip: the deployer holds the same rule after merge.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys

IDENT = r'(?:[a-z_][a-z0-9_]*|"[^"]+")'
QUAL = rf"{IDENT}(?:\.{IDENT})?"
CREATE_TABLE = re.compile(rf"^create table (?:if not exists )?(?P<table>{QUAL}) ?\((?P<body>.*)\)$")
CREATE_INDEX = re.compile(rf"^create (?:unique )?index (?P<conc>concurrently )?(?:if not exists )?(?:{IDENT} )?"
                          rf"on (?:only )?(?P<table>{QUAL})(?: using [a-z]+)? ?\(.*\)(?: where .*)?$")
ALTER_ADD = re.compile(rf"^alter table (?:if exists )?(?:only )?(?P<table>{QUAL}) (?P<clauses>add .*)$")
ADD_COLUMN = re.compile(rf"^add (?:column )?(?:if not exists )?(?P<col>{IDENT}) (?P<type>.+)$")
TYPE_TOKEN = re.compile(r"^(?:[a-z_][a-z0-9_]*|\(\d+(?: ?, ?\d+)?\)|\[\])$")
NOT_A_TYPE = {"not", "default", "references", "check", "unique", "primary", "key", "generated", "constraint",
              "collate", "using", "identity", "as", "always", "stored", "on", "foreign"}
TABLE_BODY_FORBIDDEN = re.compile(r"\b(?:references|foreign|inherits|partition)\b")


def content_hash(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def statements(sql: str) -> list[str] | None:
    """Statements with comments removed, string literal contents masked to ``''`` and whitespace collapsed,
    lower-cased. None when the text uses anything this reader does not handle."""
    out, cur, i, n = [], [], 0, len(sql)
    while i < n:
        c = sql[i]
        if c == "'":
            j = i + 1
            while j < n:
                if sql[j] == "'" and j + 1 < n and sql[j + 1] == "'":
                    j += 2
                elif sql[j] == "'":
                    break
                else:
                    j += 1
            if j >= n:
                return None
            cur.append("''")
            i = j + 1
        elif c == '"':
            j = sql.find('"', i + 1)
            if j < 0:
                return None
            cur.append(sql[i:j + 1])
            i = j + 1
        elif sql.startswith("--", i):
            j = sql.find("\n", i)
            i = n if j < 0 else j
        elif sql.startswith("/*", i) or c in "$\\":
            return None
        elif c == ";":
            out.append("".join(cur))
            cur = []
            i += 1
        else:
            cur.append(c.lower())
            i += 1
    out.append("".join(cur))
    norm = []
    for s in out:
        s = re.sub(r"\s+", " ", s).strip()
        s = re.sub(r"\(\s+", "(", s)
        s = re.sub(r"\s+\)", ")", s)
        s = re.sub(r"\s*,\s*", ", ", s)
        if s:
            norm.append(s)
    return norm


def _split_top(text: str) -> list[str]:
    """Split on commas outside parentheses."""
    parts, depth, cur = [], 0, []
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur).strip())
    return parts


def _nullable_type(spec: str) -> bool:
    tokens = re.findall(r"\(\d+(?: ?, ?\d+)?\)|\[\]|[^\s()\[\]]+|[()\[\]]", spec.replace(" (", "("))
    tokens = [t.replace(" ", "") if t.startswith("(") else t for t in tokens]
    if not tokens or not all(TYPE_TOKEN.match(t) for t in tokens):
        return False
    words = [t for t in tokens if t[0] not in "(["]
    if any(w in NOT_A_TYPE for w in words):
        return False
    # A trailing bare NULL is an explicit nullable marker; it must not be the type itself.
    return words[0] != "null"


def classify(sql: str) -> tuple[bool, str]:
    """(additive, why). Fails closed: the first statement outside the allow-list makes it not additive."""
    stmts = statements(sql)
    if stmts is None:
        return False, "uses block comments, dollar quoting or an unterminated literal"
    if not stmts:
        return False, "has no statements"
    created: set[str] = set()
    for s in stmts:
        m = CREATE_TABLE.match(s)
        if m:
            if TABLE_BODY_FORBIDDEN.search(m.group("body")):
                return False, f"creates a table with a foreign key: {s[:80]}"
            created.add(m.group("table"))
            continue
        m = CREATE_INDEX.match(s)
        if m:
            if m.group("conc") or m.group("table") in created:
                continue
            return False, f"builds an index on an existing table without CONCURRENTLY: {s[:80]}"
        m = ALTER_ADD.match(s)
        if m:
            for clause in _split_top(m.group("clauses")):
                c = ADD_COLUMN.match(clause)
                if not c or c.group("col") in ("constraint", "primary", "unique", "foreign", "check") \
                        or not _nullable_type(c.group("type")):
                    return False, f"adds something other than a nullable column with no default: {clause[:80]}"
            continue
        return False, f"is not on the additive allow-list: {s[:80]}"
    return True, "additive"


def sorts_after_applied(name: str, applied: list[str]) -> tuple[bool, str]:
    """Whether ``name`` sorts after every other ``.sql`` file in ``applied`` (the directory's applied files)."""
    others = sorted(a for a in applied if a.endswith(".sql") and a != name)
    if others and name <= others[-1]:
        return False, f"sorts below applied {others[-1]}"
    return True, "sorts last"


def git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout


def pr_labels() -> set[str] | None:
    """Labels of the pull request under check, read live; None when there is no pull request yet."""
    env = dict(os.environ)
    if env.get("GITHUB_TOKEN") and not env.get("GH_TOKEN"):
        env["GH_TOKEN"] = env["GITHUB_TOKEN"]
    if env.get("GITHUB_EVENT_NAME") == "pull_request":
        with open(env["GITHUB_EVENT_PATH"], encoding="utf-8") as f:
            pr = json.load(f)["pull_request"]
        live = subprocess.run(["gh", "api", f"repos/{env['GITHUB_REPOSITORY']}/issues/{pr['number']}/labels"],
                              capture_output=True, text=True, env=env)
        labels = json.loads(live.stdout) if live.returncode == 0 else pr.get("labels", [])
        return {lab["name"] for lab in labels}
    local = subprocess.run(["gh", "pr", "view", "--json", "labels"], capture_output=True, text=True, env=env)
    if local.returncode != 0:
        return None
    return {lab["name"] for lab in json.loads(local.stdout).get("labels", [])}


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: migrations_additive.py BASE_REF", file=sys.stderr)
        return 2
    base = argv[1]
    if os.environ.get("GITHUB_EVENT_NAME", "pull_request") != "pull_request":
        print("migrations_additive: checked on the pull request; after merge the deployer holds the same rule.")
        return 0
    os.chdir(git("rev-parse", "--show-toplevel").strip())
    changed = git("diff", "--name-only", "--diff-filter=AM", "--no-renames", f"{base}...HEAD", "--",
                  "backend-go/*migrations/*.sql").split()
    refused = []
    for path in changed:
        raw = subprocess.run(["git", "show", f"HEAD:{path}"], capture_output=True, check=True).stdout
        ok, why = classify(raw.decode("utf-8", "replace"))
        if ok:
            directory, name = path.rsplit("/", 1)
            applied = [p.rsplit("/", 1)[-1] for p in git("ls-tree", "--name-only", base, "--", directory + "/").split()]
            ok, why = sorts_after_applied(name, applied)
        print(f"{path}: {'additive' if ok else 'not additive: ' + why} ({content_hash(raw)})")
        if not ok:
            refused.append(path)
    if not refused:
        return 0
    labels = pr_labels()
    if labels is not None and "deploy-approved" in labels:
        print("deploy-approved covers these content hashes; the deployer records them at merge.")
        return 0
    if labels is None:
        print("warning: no pull request yet; open one and ask for deploy-approved, or its CI refuses these "
              "migrations.", file=sys.stderr)
        return 0
    print(f"::error::{len(refused)} migration(s) are not provably additive. Destructive or data-changing "
          "migrations need David through Release: ask for the deploy-approved label, then re-run this job. "
          "A later byte change needs a new approval.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
