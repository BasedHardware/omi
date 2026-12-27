#!/usr/bin/env python3
"""migrations_additive.py BASE: refuse a new Go migration that is not provably additive unless deploy-approved.

Ruling (David, 2026-12-20, ANX ev_e278407d08dca124e343212db88251e8, amends R-20261202-01): a migration that
this classifier proves additive merges and deploys with no per-change approval. The file must also sort after
every migration in its directory at BASE: a new 015 below an applied 016 is not additive.

Additive here is the part of the ruling the Go installer can apply on its own (cmd/workerd/install_schema.go
additiveSQL, one transaction per file): only ``ALTER TABLE <table> ADD [COLUMN] [IF NOT EXISTS] <column>
<type>`` with one of its built-in types, so the column is nullable with no default. A new table is not
applied by the installer, and CREATE INDEX CONCURRENTLY cannot run in a transaction, so both still need
deploy-approved. The tokenizer follows additiveSQL: double quotes, dollar quoting, backslashes, NUL and block
comments are refused, and a -- comment ends at \\n or \\r as in PostgreSQL.

Anything else needs the ``deploy-approved`` label, which approves the file's content hash; the deployer holds
the same rule after merge (omi-workspace infra/deployer/migration_classifier.py, keep the two in step). The
label is read live from the pull request; adding or removing it re-runs this check (requires_pr_body, so
pr-metadata.yml runs it on labeled/unlabeled). Before a pull request exists (local pre-push) it only warns,
so the branch can still be pushed to ask for approval. Push and merge-queue runs skip.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys

LITERAL_OR_COMMENT = re.compile(r"'[^'\r\n]*'|--[^\r\n]*")
BANNED = re.compile(r"\b(drop|type|update|delete|truncate|rename|insert|merge|concurrently|commit|rollback|call|"
                    r"do|copy|execute|select)\b", re.I | re.A)
ADD_COLUMN = re.compile(r"^alter\s+table\s+\w+\s+add\s+(column\s+)?(if\s+not\s+exists\s+)?\w+\s+"
                        r"(text|boolean|bigint|integer|int|uuid|jsonb|bytea|timestamptz|date|double\s+precision)$",
                        re.I | re.A)


def content_hash(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def classify(sql: str) -> tuple[bool, str]:
    """(additive, why). Fails closed: anything outside the allow-list makes the file not additive."""
    if any(c in sql for c in "$\\\"\x00") or "/*" in sql:
        return False, "uses double quotes, dollar quoting, backslashes, NUL or block comments"
    masked = LITERAL_OR_COMMENT.sub(lambda m: " " if m.group().startswith("--") else "''", sql)
    if "'" in masked.replace("''", ""):
        return False, "has an unterminated or multi-line string literal"
    found = False
    for statement in masked.split(";"):
        statement = statement.strip()
        if not statement:
            continue
        if not ADD_COLUMN.match(statement) or BANNED.search(statement):
            return False, f"is not a nullable built-in ADD COLUMN: {' '.join(statement.split())[:80]}"
        found = True
    return (True, "additive") if found else (False, "has no statements")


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
            number = json.load(f)["pull_request"]["number"]
        # pulls/N needs only pull-requests: read; a failed read refuses rather than trusting event-time labels.
        live = subprocess.run(["gh", "api", f"repos/{env['GITHUB_REPOSITORY']}/pulls/{number}", "--jq",
                               "[.labels[].name]"], capture_output=True, text=True, env=env, check=True)
        return set(json.loads(live.stdout))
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
