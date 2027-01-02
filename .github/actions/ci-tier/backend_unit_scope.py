#!/usr/bin/env python3
"""Decide whether the backend unit suite applies to this run.

The workflow starts for every pull request, but draft pull requests defer the heavy `Backend unit suite`
check until `ready_for_review`. Non-draft pull requests publish this check and can require it. On a non-draft
pull request that changes nothing the suite covers, the shards are skipped and the gate job reports success.

Pull requests use the unit workflow's push paths plus Flutter backend client paths. Merge groups
use backend and Flutter backend client paths. Both also check paths referenced by backend unit tests.
Other callers can use the workflow's pull-request paths.
Missing or unreadable changed files fail closed.

    backend_unit_scope.py --workflow .github/workflows/backend-unit-tests.yml --event pull_request \
        --repo OWNER/REPO --pr 123        # writes applies=true|false and reason=... to $GITHUB_OUTPUT
    backend_unit_scope.py --workflow .github/workflows/backend-unit-tests.yml --event merge_group \
        --changed-files-file /tmp/merge-group-paths
"""

import argparse
import os
import re
import runpy
import subprocess
import sys
from pathlib import Path

FILE_LIMIT = 3000  # the pull-request files API stops here; at or past it the list is not trusted
FLUTTER_BACKEND_CLIENT_PATH = "app/lib/backend/**"


def workflow_paths(text, event):
    """Read a workflow trigger's paths by indentation, without a YAML library."""
    paths, state = [], None
    for line in text.splitlines():
        if re.fullmatch(rf"  {event}:\s*", line):
            state = "event"
        elif state and re.fullmatch(r"  \S.*", line):
            break  # the next trigger
        elif state == "event" and re.fullmatch(r"    paths:\s*", line):
            state = "paths"
        elif state == "paths":
            match = re.fullmatch(r"      - (['\"]?)(.+)\1\s*", line)
            if match:
                paths.append(match.group(2))
            elif line.strip() and not line.strip().startswith("#"):
                break
    return paths


def glob_regex(pattern):
    out, i = [], 0
    while i < len(pattern):
        if pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("".join(out), re.DOTALL)


def covers(patterns, files):
    regexes = [glob_regex(pattern) for pattern in patterns]
    return next((name for name in files if any(regex.fullmatch(name) for regex in regexes)), None)


def changed_files(repo, pr, runner=subprocess.run):
    done = runner(
        [
            "gh",
            "api",
            "--paginate",
            f"repos/{repo}/pulls/{pr}/files?per_page=100",
            "--jq",
            ".[] | .filename, (.previous_filename // empty)",
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if done.returncode:
        raise RuntimeError(f"gh api exited {done.returncode}: {(done.stderr or '').strip()[:200]}")
    return [line for line in done.stdout.splitlines() if line]


def selected_test(files):
    """A backend unit test the selector picks for these paths, by the same rules that later build the shards."""
    if not any("/" in name and not name.startswith("backend/") for name in files):
        return None
    selector = runpy.run_path(str(Path(__file__).resolve().parents[3] / "backend/scripts/select_backend_unit_tests.py"))
    tests, _ = selector["tests_for_changed_paths"](files, selector["discover_all_tests"](), allow_full_suite=False)
    return min(tests, default=None)


def decide(
    event,
    workflow_text,
    repo,
    pr,
    runner=subprocess.run,
    merge_group_files=None,
    merge_group_filter="backend",
    pull_request_files=None,
):
    """(applies, reason). Anything unexpected applies."""
    if event == "merge_group":
        try:
            patterns = (
                workflow_paths(workflow_text, "pull_request")
                if merge_group_filter == "pull_request"
                else ["backend/**", FLUTTER_BACKEND_CLIENT_PATH]
            )
            if not patterns:
                return True, "no pull-request paths found in the workflow"
            if merge_group_files is None:
                return True, "merge-group changed paths are unavailable"
            files = merge_group_files
            hit = covers(patterns, files) if files else None
            if hit:
                return True, f"changes {hit!r}"
            if merge_group_filter == "backend" and (test := selected_test(files)):
                return True, f"selects backend unit test: {test}"
            if not files:
                return False, "merge group has no changed paths"
            return False, f"none of {len(files)} merge-group changed paths is covered by the suite"
        except Exception as error:  # noqa: BLE001 - run the suite rather than skip it on any doubt
            return True, f"scope lookup failed: {error}"
    if event != "pull_request":
        return True, f"{event or 'unknown'} event"
    try:
        patterns = workflow_paths(workflow_text, "push")
        if not patterns:
            return True, "no paths found for the event"
        patterns.append(FLUTTER_BACKEND_CLIENT_PATH)
        if pull_request_files is not None:
            files = pull_request_files
        else:
            if not repo or not str(pr).isdigit():
                return True, "pull request not identified"
            files = changed_files(repo, pr, runner)
        if not files:
            return True, "the pull request lists no changed files"
        if len(files) >= FILE_LIMIT:
            return True, f"{len(files)} changed paths, at the API limit"
        hit = covers(patterns, files)
        if hit:
            return True, f"changes {hit}"
        if test := selected_test(files):
            return True, f"selects backend unit test: {test}"
        return False, f"none of {len(files)} changed paths is covered by the suite"
    except Exception as error:  # noqa: BLE001 - run the suite rather than skip it on any doubt
        return True, f"scope lookup failed: {error}"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--workflow", required=True)
    parser.add_argument("--event", default=os.environ.get("EVENT_NAME", ""))
    parser.add_argument("--repo", default=os.environ.get("REPO", ""))
    parser.add_argument("--pr", default=os.environ.get("PR_NUMBER", ""))
    parser.add_argument("--changed-files-file", default=os.environ.get("CHANGED_FILES_FILE", ""))
    parser.add_argument("--merge-group-filter", choices=("backend", "pull_request"), default="backend")
    args = parser.parse_args(argv)
    try:
        with open(args.workflow, encoding="utf-8") as stream:
            text = stream.read()
    except OSError:
        text = ""
    changed = None
    if args.changed_files_file:
        try:
            with open(args.changed_files_file, "rb") as stream:
                changed = [os.fsdecode(path) for path in stream.read().split(b"\0") if path]
        except OSError:
            pass
    applies, reason = decide(
        args.event,
        text,
        args.repo,
        args.pr,
        merge_group_files=changed if args.event == "merge_group" else None,
        merge_group_filter=args.merge_group_filter,
        pull_request_files=changed if args.event == "pull_request" else None,
    )
    line = f"applies={'true' if applies else 'false'}\nreason={reason}\n"
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as stream:
            stream.write(line)
    print(f"Backend unit scope: applies={'true' if applies else 'false'} ({reason})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
