#!/usr/bin/env python3
"""Reject unapproved growth of oversized product-source files.

The target branch is the ratchet. For every changed Swift, Rust, backend
Python, or hand-written Dart under ``app/lib`` source, this check compares
``--base`` with the synthetic merge of ``--base`` and ``--head``.
Reductions therefore become the next ceiling automatically after merge, and
unrelated pull requests never edit a shared line-count ledger.

Exceptional growth must be declared in pull-request metadata:

``Line-Count-Exception: path | BASE -> CURRENT | reason``

A declaration approves a growth allowance of ``CURRENT - BASE`` lines for that
path. Only the endpoints drift when the target branch moves; the signed delta
does not -- except when the target branch edits the same file. Re-integrating it
(a merge, or an update of the branch) then moves the delta by a line or two, and a
declaration that was correct on the previous head reads as an overrun on the next
one. The three pull requests that failed this way in the 24 hours to 2026-12-02
drifted by 1, 4, and 1 line, and each needed nothing more than a refreshed number,
which cannot be authored into the commit. The comparison therefore allows
``MERGE_DRIFT_TOLERANCE`` lines of that drift. Growth beyond the allowance and that
tolerance still fails closed and names the exact replacement declaration;
duplicate, unsupported-path, or malformed declarations fail closed too. A
declaration the diff no longer needs -- because the target branch absorbed an
equivalent edit, or the author trimmed the growth away -- is reported as a warning
rather than a failure.

A new hand-written Dart file under ``app/lib`` (absent at ``--base``) may hold at
most ``NEW_APP_FILE_LIMIT`` lines, and no declaration raises that: split it. The
app's god-files (``local_wal_sync.dart`` past 5,000 lines) each started small and
grew one exception at a time (SCA-9455). Existing files keep the regime above.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

THRESHOLD = 1500
NEW_APP_FILE_LIMIT = 500
# Lines the signed delta may move on an unchanged author change when the target branch re-integrates
# its own edits to the same file. Measured drift: #26700 +1, #26332 +4, #26205 +1 in the 24 hours to
# 2026-12-02. The declaration's endpoints cannot be authored into a commit, so a rerun of the same
# head reads the moved delta; this bound absorbs the churn without giving up the allowance check.
MERGE_DRIFT_TOLERANCE = 4
EXCEPTION_PREFIX = "Line-Count-Exception:"
EXCEPTION_RE = re.compile(
    r"^Line-Count-Exception:\s*(?P<path>[^|]+?)\s*\|\s*"
    r"(?P<base>\d+)\s*->\s*(?P<current>\d+)\s*\|\s*(?P<reason>\S.*)$"
)
DESKTOP_ROOT = "desktop/macos/"
BACKEND_ROOT = "backend/"
APP_LIB_ROOT = "app/lib/"
VENDORED_PARTS = {
    ".git",
    ".build",
    ".venv",
    "venv",
    "vendor",
    "vendored",
    "third_party",
    "third-party",
    "node_modules",
    "Pods",
    "Carthage",
    "target",
}
TEST_PARTS = {"test", "tests", "Tests"}
# Dart-only generated path parts. Swift already uses the capital-G ``Generated``
# directory; Flutter writes ``lib/gen/`` and ``lib/backend/schema/gen/``.
DART_GENERATED_PATH_PARTS = {"gen"}
DART_GENERATED_NAME_PREFIXES = ("firebase_options",)


def _is_generated_app_dart(path: PurePosixPath) -> bool:
    """Match the generated Dart the existing ``.g.`` / ``.gen.`` / ``Generated`` filters miss."""

    if any(part in DART_GENERATED_PATH_PARTS for part in path.parts):
        return True
    name = path.name
    if name.startswith(DART_GENERATED_NAME_PREFIXES):
        return True
    # Hand-written ``app_localizations_helper.dart`` must stay in scope; only
    # the flutter_gen_l10n outputs under ``l10n/`` / ``gen_l10n/`` are generated.
    if name.startswith("app_localizations") and any(part in {"l10n", "gen_l10n"} for part in path.parts):
        return True
    return False


@dataclass(frozen=True)
class LineCountException:
    path: str
    base_count: int
    current_count: int
    reason: str
    line_number: int


def clean_git_env() -> dict[str, str]:
    # Hooks and nested Git commands may export repository-specific variables beyond the familiar
    # GIT_DIR/GIT_WORK_TREE pair (for example GIT_COMMON_DIR or GIT_INDEX_FILE). None are inputs to
    # this check, so drop the entire Git namespace before operating on the explicit ``cwd`` repo.
    return {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}


def repo_root(explicit: str | None) -> Path:
    return Path(explicit).resolve() if explicit else Path(__file__).resolve().parents[2]


def is_product_source(relative: str) -> bool:
    path = PurePosixPath(relative)
    parts = path.parts
    if path.is_absolute() or not parts or any(part in {".", ".."} for part in parts):
        return False
    if any(part in VENDORED_PARTS or part == "Generated" for part in parts):
        return False
    if any(part in TEST_PARTS for part in parts):
        return False
    name = path.name
    if ".gen." in name or ".g." in name or name.startswith("test_") or name.endswith("_test.py"):
        return False
    if relative.startswith(BACKEND_ROOT):
        return path.suffix == ".py"
    if relative.startswith(DESKTOP_ROOT):
        return path.suffix in {".swift", ".rs"}
    if relative.startswith(APP_LIB_ROOT) and path.suffix == ".dart":
        return not _is_generated_app_dart(path)
    return False


def line_count_text(source: str) -> int:
    return source.count("\n") + (0 if not source or source.endswith("\n") else 1)


def source_count(root: Path, relative: str) -> int | None:
    path = root / relative
    return line_count_text(path.read_text(encoding="utf-8")) if path.is_file() else None


def verify_commit(root: Path, ref: str, label: str) -> None:
    result = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"],
        cwd=root,
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env=clean_git_env(),
    )
    if result.returncode:
        raise ValueError(f"cannot resolve {label} commit {ref!r}: {result.stderr.strip()}")


def synthetic_merge_tree(root: Path, base: str, head: str) -> str:
    result = subprocess.run(
        ["git", "merge-tree", "--write-tree", base, head],
        cwd=root,
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env=clean_git_env(),
    )
    if result.returncode:
        details = (result.stderr or result.stdout).strip()
        raise ValueError(f"cannot measure the synthetic merge of {head} into {base}: {details}")
    tree = result.stdout.splitlines()[0].strip() if result.stdout else ""
    if not re.fullmatch(r"[0-9a-fA-F]{40,64}", tree):
        raise ValueError(f"git merge-tree returned an invalid tree id for {head} and {base}")
    return tree


def source_counts_at_refs(root: Path, wanted: list[tuple[str, str]]) -> dict[tuple[str, str], int | None]:
    """Line count of each (ref, path), or None where the ref has no such file, from one git process for all of them."""
    result = subprocess.run(
        ["git", "cat-file", "--batch"],
        cwd=root,
        check=False,
        input="".join(f"{ref}:{relative}\n" for ref, relative in wanted).encode("utf-8"),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=clean_git_env(),
    )
    if result.returncode:
        raise ValueError(f"cannot read source files: {result.stderr.decode('utf-8', 'replace').strip()}")
    counts: dict[tuple[str, str], int | None] = {}
    output, offset = result.stdout, 0
    for ref, relative in wanted:
        end = output.index(b"\n", offset)
        header = output[offset:end]
        offset = end + 1
        if header.endswith(b" missing"):
            counts[ref, relative] = None
            continue
        _, kind, size = header.rsplit(b" ", 2)
        if kind != b"blob":
            raise ValueError(f"cannot read {relative} at {ref}: it is a {kind.decode()}, not a file")
        source = output[offset : offset + int(size)].decode("utf-8")
        offset += int(size) + 1
        counts[ref, relative] = line_count_text(source.replace("\r\n", "\n").replace("\r", "\n"))
    return counts


def read_changed_files(path: Path) -> set[str]:
    return {line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()}


def changed_product_sources(changed: set[str]) -> list[str]:
    return sorted(relative for relative in changed if is_product_source(relative))


def parse_exceptions(body: str) -> tuple[dict[str, LineCountException], list[str]]:
    exceptions: dict[str, LineCountException] = {}
    failures: list[str] = []
    for line_number, raw_line in enumerate(body.splitlines(), start=1):
        if not raw_line.lstrip().startswith(EXCEPTION_PREFIX):
            continue
        match = EXCEPTION_RE.fullmatch(raw_line.strip())
        if match is None:
            failures.append(
                f"PR body line {line_number}: malformed {EXCEPTION_PREFIX} declaration; expected "
                "'Line-Count-Exception: path | BASE -> CURRENT | reason'"
            )
            continue
        relative = match.group("path").strip()
        reason = match.group("reason").strip()
        if not is_product_source(relative):
            failures.append(f"PR body line {line_number}: unsupported product source path {relative!r}")
            continue
        if len(reason) < 12 or len(reason) > 500:
            failures.append(f"PR body line {line_number}: exception reason must be 12-500 characters")
            continue
        if relative in exceptions:
            failures.append(f"PR body line {line_number}: duplicate exception for {relative}")
            continue
        exceptions[relative] = LineCountException(
            path=relative,
            base_count=int(match.group("base")),
            current_count=int(match.group("current")),
            reason=reason,
            line_number=line_number,
        )
    return exceptions, failures


def requires_exception(base_count: int | None, current_count: int | None) -> bool:
    if current_count is None or current_count < THRESHOLD:
        return False
    return current_count > (base_count or 0)


def evaluate_changes(
    root: Path,
    base: str,
    changed: set[str],
    exceptions: dict[str, LineCountException],
    *,
    candidate_ref: str | None = None,
) -> list[str]:
    failures: list[str] = []
    used: set[str] = set()
    measured = {*changed_product_sources(changed), *(path for path in exceptions if path in changed)}
    refs = [base] if candidate_ref is None else [base, candidate_ref]
    at_refs = source_counts_at_refs(root, [(ref, path) for ref in refs for path in sorted(measured)])
    for relative in changed_product_sources(changed):
        current = at_refs[candidate_ref, relative] if candidate_ref is not None else source_count(root, relative)
        base_value = at_refs[base, relative]
        if (
            base_value is None
            and current is not None
            and current > NEW_APP_FILE_LIMIT
            and relative.startswith(APP_LIB_ROOT)
        ):
            failures.append(
                f"{relative}: a new app/lib file has {current} lines; new files may hold at most {NEW_APP_FILE_LIMIT}. "
                "Split it by responsibility; a Line-Count-Exception does not apply to new files."
            )
            continue
        if not requires_exception(base_value, current):
            continue
        expected_base = base_value or 0
        exception = exceptions.get(relative)
        if exception is None:
            failures.append(
                f"{relative}: grew from {expected_base} to {current} lines against {base}. Split the file, or add "
                f"'Line-Count-Exception: {relative} | {expected_base} -> {current} | reason' to the PR body."
            )
            continue
        used.add(relative)
        # Compare growth, not endpoints: the target branch moves under an open pull request, so the
        # absolute counts a correct declaration was written against go stale with no author action.
        # Re-integrating the target's own edits to this file moves the delta itself by a line or two,
        # so the allowance carries a measured drift tolerance; past it the declaration fails.
        declared_growth = exception.current_count - exception.base_count
        actual_growth = current - expected_base
        refreshed = (
            f"'Line-Count-Exception: {relative} | {expected_base} -> {current} | {exception.reason}'"
        )
        if actual_growth > declared_growth + MERGE_DRIFT_TOLERANCE:
            failures.append(
                f"PR body line {exception.line_number}: {relative} declares growth of {declared_growth} line(s) "
                f"({exception.base_count} -> {exception.current_count}), but the diff grows {actual_growth} line(s) "
                f"({expected_base} -> {current}), past the {MERGE_DRIFT_TOLERANCE}-line merge-drift tolerance. "
                f"Raise the declaration to {refreshed}."
            )
        elif actual_growth > declared_growth:
            print(
                f"NOTE: PR body line {exception.line_number}: {relative} grew {actual_growth} line(s) "
                f"({expected_base} -> {current}) past the declared allowance of {declared_growth}, within the "
                f"{MERGE_DRIFT_TOLERANCE}-line merge-drift tolerance. Refresh the stale endpoints with {refreshed}."
            )

    # An approval nobody needs is not a defect, and whether one is still needed is not stable while the
    # pull request is open: the target branch can absorb an equivalent edit, erasing the growth a correct
    # declaration was written for. Report the leftovers, do not fail on them.
    for relative, exception in exceptions.items():
        if relative in used:
            continue
        if relative not in changed:
            print(f"WARN: PR body line {exception.line_number}: unused exception for unchanged source {relative}")
            continue
        current = at_refs[candidate_ref, relative] if candidate_ref is not None else source_count(root, relative)
        base_value = at_refs[base, relative]
        print(
            f"WARN: PR body line {exception.line_number}: unused exception for {relative}; current/base counts "
            f"{current}/{base_value or 0} do not require approval"
        )
    return failures


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", help="Repository root (default: inferred from this script)")
    parser.add_argument("--changed-files", type=Path, required=True)
    parser.add_argument(
        "--base",
        required=True,
        help="Current target-branch commit used as the line-count ceiling",
    )
    parser.add_argument(
        "--head",
        required=True,
        help="Candidate commit merged with --base before source lines are counted",
    )
    parser.add_argument(
        "--pr-body-file",
        type=Path,
        help="PR body containing exact Line-Count-Exception entries",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    root = repo_root(args.root)
    try:
        verify_commit(root, args.base, "base")
        verify_commit(root, args.head, "head")
        candidate_tree = synthetic_merge_tree(root, args.base, args.head)
        changed = read_changed_files(args.changed_files)
        body = args.pr_body_file.read_text(encoding="utf-8") if args.pr_body_file else ""
        exceptions, failures = parse_exceptions(body)
        failures.extend(
            evaluate_changes(
                root,
                args.base,
                changed,
                exceptions,
                candidate_ref=candidate_tree,
            )
        )
    except (OSError, UnicodeError, ValueError) as error:
        print(f"FAIL: {error}", file=sys.stderr)
        return 2
    if failures:
        print("FAIL: product file line-count ratchet", file=sys.stderr)
        print("\n".join(f"- {failure}" for failure in failures), file=sys.stderr)
        return 1
    count = len(changed_product_sources(changed))
    print(f"OK: no unapproved line-count increase across {count} changed product source file(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
