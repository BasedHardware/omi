#!/usr/bin/env python3
"""Decide whether the backend unit suite applies to this run.

The workflow starts for every pull request, but draft pull requests defer the heavy `Backend unit suite`
check until `ready_for_review`. Non-draft pull requests publish this check and can require it. On a non-draft
pull request that changes nothing the suite covers, the shards are skipped and the gate job reports success.

Pull requests use the unit workflow's push paths. Merge groups use backend/** for the unit suite and
the workflow's pull-request paths, or a `--paths-file` when the policy lives outside the trigger, for
emulator proofs. Missing or unreadable changed files fail closed.

    backend_unit_scope.py --workflow .github/workflows/backend-unit-tests.yml --event pull_request \
        --repo OWNER/REPO --pr 123        # writes applies=true|false and reason=... to $GITHUB_OUTPUT
    backend_unit_scope.py --workflow .github/workflows/backend-unit-tests.yml --event merge_group \
        --changed-files-file /tmp/merge-group-paths
    backend_unit_scope.py --event pull_request \
        --paths-file .github/actions/ci-tier/backend_emulator_proof_paths.txt \
        --changed-files-file /tmp/pull-request-paths
"""
import argparse
import os
import re
import subprocess
import sys

FILE_LIMIT = 3000      # the pull-request files API stops here; at or past it the list is not trusted


def workflow_paths(text, event):
    """Read a workflow trigger's paths by indentation, without a YAML library."""
    paths, state = [], None
    for line in text.splitlines():
        if re.fullmatch(rf"  {event}:\s*", line):
            state = "event"
        elif state and re.fullmatch(r"  \S.*", line):
            break                                   # the next trigger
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
    done = runner(["gh", "api", "--paginate", f"repos/{repo}/pulls/{pr}/files?per_page=100",
                   "--jq", ".[] | .filename, (.previous_filename // empty)"],
                  capture_output=True, text=True, timeout=120)
    if done.returncode:
        raise RuntimeError(f"gh api exited {done.returncode}: {(done.stderr or '').strip()[:200]}")
    return [line for line in done.stdout.splitlines() if line]


def paths_file(path):
    """Read one glob per line. Unreadable files return None so scope fails closed."""
    try:
        with open(path, encoding="utf-8") as stream:
            lines = stream.read().splitlines()
    except OSError:
        return None
    return [line.strip() for line in lines if line.strip() and not line.strip().startswith("#")]


def decide(event, workflow_text, repo, pr, runner=subprocess.run, merge_group_files=None,
           merge_group_filter="backend", path_patterns=None, pull_request_files=None):
    """(applies, reason). Anything unexpected applies."""
    if event == "merge_group":
        try:
            if path_patterns is not None:
                patterns = path_patterns
            else:
                patterns = workflow_paths(workflow_text, "pull_request") if merge_group_filter == "pull_request" else ["backend/**"]
            if not patterns:
                return True, "no pull-request paths found in the workflow"
            if merge_group_files is None:
                return True, "merge-group changed paths are unavailable"
            files = merge_group_files
            hit = covers(patterns, files) if files else None
            if hit:
                return True, f"changes {hit!r}"
            if not files:
                return False, "merge group has no changed paths"
            return False, f"none of {len(files)} merge-group changed paths is covered by the suite"
        except Exception as error:  # noqa: BLE001 - run the suite rather than skip it on any doubt
            return True, f"scope lookup failed: {error}"
    if event != "pull_request":
        return True, f"{event or 'unknown'} event"
    try:
        patterns = path_patterns if path_patterns is not None else workflow_paths(workflow_text, "push")
        if not patterns:
            return True, "no paths found for the event"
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
    parser.add_argument("--paths-file", default=os.environ.get("PATHS_FILE", ""))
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
    patterns = paths_file(args.paths_file) if args.paths_file else None
    applies, reason = decide(
        args.event, text, args.repo, args.pr,
        merge_group_files=changed if args.event == "merge_group" else None,
        merge_group_filter=args.merge_group_filter,
        path_patterns=patterns,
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
