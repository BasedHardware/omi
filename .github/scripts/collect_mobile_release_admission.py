#!/usr/bin/env python3
"""Collect and normalize GitHub evidence for a Codemagic mobile tag build.

The caller supplies a GitHub token with read-only Actions/check access. This
module performs the authenticated reads and emits the bounded input consumed by
``verify_mobile_release_admission.py``; the verifier itself stays hermetic.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
from typing import Any, Callable
import urllib.error
import urllib.parse
import urllib.request

from verify_mobile_release_admission import (
    ANDROID_CHECK_NAME,
    ANDROID_EMULATOR_STEP,
    ANDROID_QUEUE_CHECK_NAME,
    EXPECTED_REPOSITORY,
    MAIN_BRANCH,
    MAIN_MERGE_GROUP_PREFIX,
    MOBILE_CHECK_NAME,
    MOBILE_WORKFLOW_NAME,
    MOBILE_WORKFLOW_PATH,
    RELEASE_WORKFLOW_NAME,
    RELEASE_WORKFLOW_PATH,
    MobileReleaseAdmissionError,
    is_ota_hotfix_branch,
    require_full_sha,
    validate_admission,
)

API_ROOT = "https://api.github.com"
JsonGetter = Callable[[str], dict[str, Any]]
GITHUB_PAGE_SIZE = 100
MAX_PAGINATION_PAGES = 10
_MISSING = object()


class AdmissionCollectionError(RuntimeError):
    """GitHub did not provide complete, trusted admission evidence."""


def _one(items: object, *, label: str, predicate: Callable[[dict[str, Any]], bool]) -> dict[str, Any]:
    if not isinstance(items, list):
        raise AdmissionCollectionError(f"{label} response is malformed")
    matches = [item for item in items if isinstance(item, dict) and predicate(item)]
    if len(matches) != 1:
        raise AdmissionCollectionError(f"expected one {label}, found {len(matches)}")
    return matches[0]


def _paginated_items(
    get: JsonGetter,
    path: str,
    *,
    key: str,
    label: str,
) -> list[dict[str, Any]]:
    """Read one bounded GitHub list endpoint without trusting page-one ordering.

    These endpoints return ``total_count`` in normal GitHub responses, but the
    existing hermetic getter intentionally exposes only JSON objects (not HTTP
    headers).  We therefore use that count when present and also follow a full
    page when a fixture or compatible endpoint omits it.  A short page without
    enough declared results, malformed data, a changing count, or a full page
    at the bound is an admission failure rather than an implicit success.
    """
    items: list[dict[str, Any]] = []
    declared_total: object = _MISSING

    for page_number in range(1, MAX_PAGINATION_PAGES + 1):
        page_path = path if page_number == 1 else f"{path}&page={page_number}"
        try:
            response = get(page_path)
        except AdmissionCollectionError:
            raise
        except Exception as error:
            raise AdmissionCollectionError(f"{label} page {page_number} read failed") from error
        if not isinstance(response, dict):
            raise AdmissionCollectionError(f"{label} page {page_number} response is malformed")

        page_items = response.get(key)
        if not isinstance(page_items, list) or not all(isinstance(item, dict) for item in page_items):
            raise AdmissionCollectionError(f"{label} page {page_number} response is malformed")

        page_total = response.get("total_count", _MISSING)
        if page_total is not _MISSING:
            if type(page_total) is not int or page_total < 0:
                raise AdmissionCollectionError(f"{label} page {page_number} total_count is malformed")
            if declared_total is _MISSING:
                declared_total = page_total
            elif page_total != declared_total:
                raise AdmissionCollectionError(f"{label} pagination total_count changed")

        items.extend(page_items)
        if declared_total is not _MISSING:
            if declared_total > GITHUB_PAGE_SIZE * MAX_PAGINATION_PAGES:
                raise AdmissionCollectionError(f"{label} pagination exceeds the bounded page limit")
            if len(items) > declared_total:
                raise AdmissionCollectionError(f"{label} pagination returned too many items")
            if len(items) == declared_total:
                return items
            if not page_items:
                raise AdmissionCollectionError(f"{label} pagination ended before total_count was collected")
            continue

        if len(page_items) < GITHUB_PAGE_SIZE:
            return items

    raise AdmissionCollectionError(f"{label} pagination exceeded the bounded page limit")


def _is_ancestor(get: JsonGetter, *, repository: str, ancestor: str, descendant: str) -> bool:
    if ancestor == descendant:
        return True
    return get(f"/repos/{repository}/compare/{ancestor}...{descendant}").get("status") == "ahead"


def _release_eligibility(get: JsonGetter, *, repository: str, source_sha: str) -> dict[str, Any]:
    release_runs_path = (
        f"/repos/{repository}/actions/runs?head_sha={urllib.parse.quote(source_sha)}"
        "&event=push&branch=main&per_page=100"
    )
    release_runs = _paginated_items(get, release_runs_path, key="workflow_runs", label="Release Eligibility runs")
    return _one(
        release_runs,
        label="Release Eligibility run",
        predicate=lambda run: run.get("name") == RELEASE_WORKFLOW_NAME
        and run.get("path") == RELEASE_WORKFLOW_PATH
        and run.get("event") == "push"
        and run.get("status") == "completed"
        and run.get("conclusion") == "success"
        and run.get("run_attempt") == 1
        and run.get("head_branch") == "main"
        and run.get("head_sha") == source_sha
        and run.get("repository", {}).get("full_name") == repository,
    )


def collect_from_github(
    get: JsonGetter,
    *,
    repository: str,
    source_sha: str,
    platform: str = "ios",
    patch_base: str | None = None,
) -> dict[str, Any]:
    if repository != EXPECTED_REPOSITORY:
        raise AdmissionCollectionError(f"repository must be {EXPECTED_REPOSITORY}")
    if patch_base is not None:
        try:
            require_full_sha(patch_base, label="patch base SHA")
        except MobileReleaseAdmissionError as error:
            raise AdmissionCollectionError(str(error)) from error

    main_ref = get(f"/repos/{repository}/git/ref/heads/main")
    current_main_sha = main_ref.get("object", {}).get("sha") if isinstance(main_ref.get("object"), dict) else None
    if not isinstance(current_main_sha, str):
        raise AdmissionCollectionError("main ref did not return a SHA")
    is_ancestor = _is_ancestor(get, repository=repository, ancestor=source_sha, descendant=current_main_sha)
    # Only a Shorebird patch (patch_base set) may admit an off-main source: a
    # cherry-picked release/ota-* hotfix on top of the store binary's source.
    hotfix = not is_ancestor and patch_base is not None
    if not is_ancestor and not hotfix:
        raise AdmissionCollectionError("source SHA is not an ancestor of current main")
    if hotfix:
        if not (
            _is_ancestor(get, repository=repository, ancestor=patch_base, descendant=current_main_sha)
            and patch_base != source_sha
            and _is_ancestor(get, repository=repository, ancestor=patch_base, descendant=source_sha)
        ):
            raise AdmissionCollectionError("patch base must be an ancestor of both current main and the source")
    else:
        release = _release_eligibility(get, repository=repository, source_sha=source_sha)

    check_runs = _paginated_items(
        get,
        f"/repos/{repository}/commits/{source_sha}/check-runs?per_page=100",
        key="check_runs",
        label="commit check runs",
    )
    # Authenticate the originating workflow and exact job before choosing a
    # check. Push, manual re-mint, and main-targeted merge-group runs are all
    # valid mobile aggregate sources once their event-specific branch identity
    # has been checked below. A hotfix admits only manual release/ota-* runs.
    runs = {}
    run_jobs = {}

    def authenticated_check(name, events):
        candidates = []
        for check in check_runs:
            job_name = check.get("name")
            queue_android = name == ANDROID_CHECK_NAME and job_name == ANDROID_QUEUE_CHECK_NAME and not hotfix
            if not (
                (job_name == name or queue_android)
                and check.get("status") == "completed"
                and check.get("conclusion") == "success"
                and check.get("head_sha") == source_sha
            ):
                continue
            url = check.get("details_url", "")
            match = (
                re.fullmatch(rf"https://github.com/{re.escape(repository)}/actions/runs/([0-9]+)/job/([0-9]+)", url)
                if isinstance(url, str)
                else None
            )
            if match is None:
                continue
            run_id, job_id = match.groups()
            if run_id not in runs:
                runs[run_id] = get(f"/repos/{repository}/actions/runs/{run_id}")
            run = runs[run_id]
            head_repository = run.get("head_repository")
            head_repository_name = (
                head_repository.get("full_name") if isinstance(head_repository, dict) else None
            )
            if hotfix:
                trusted_branch = run.get("event") == "workflow_dispatch" and is_ota_hotfix_branch(
                    run.get("head_branch")
                )
                trusted_head_repository = head_repository_name == repository
            elif run.get("event") == "merge_group":
                branch = run.get("head_branch")
                trusted_branch = (
                    isinstance(branch, str)
                    and branch.startswith(MAIN_MERGE_GROUP_PREFIX)
                    and bool(branch[len(MAIN_MERGE_GROUP_PREFIX) :])
                )
                trusted_head_repository = head_repository_name == repository
            else:
                trusted_branch = run.get("head_branch") == MAIN_BRANCH
                trusted_head_repository = head_repository_name in {None, repository}
            if not (
                run.get("name") == MOBILE_WORKFLOW_NAME
                and run.get("path") == MOBILE_WORKFLOW_PATH
                and run.get("event") in events
                and (not queue_android or run.get("event") == "merge_group")
                and run.get("status") == "completed"
                and run.get("conclusion") == "success"
                and run.get("run_attempt") == 1
                and trusted_branch
                and trusted_head_repository
                and run.get("head_sha") == source_sha
                and run.get("repository", {}).get("full_name") == repository
            ):
                continue
            if run_id not in run_jobs:
                run_jobs[run_id] = _paginated_items(
                    get,
                    f"/repos/{repository}/actions/runs/{run_id}/jobs?per_page=100",
                    key="jobs",
                    label=f"{name} jobs",
                )
            job = _one(
                run_jobs[run_id],
                label=f"{job_name} job",
                predicate=lambda job: str(job.get("id")) == job_id
                and job.get("name") == job_name
                and job.get("status") == "completed"
                and job.get("conclusion") == "success",
            )
            step = None
            if queue_android:
                # A scope-only run can be green while skipping every emulator step.
                steps = job.get("steps")
                if not isinstance(steps, list):
                    continue
                matches = [s for s in steps if isinstance(s, dict) and s.get("name") == ANDROID_EMULATOR_STEP]
                if (
                    len(matches) != 1
                    or matches[0].get("status") != "completed"
                    or matches[0].get("conclusion") != "success"
                ):
                    continue
                step = {key: matches[0][key] for key in ("name", "status", "conclusion")}
            candidates.append((check, run, step))
        if not candidates:
            raise AdmissionCollectionError(f"no first-attempt successful canonical {name} for source")
        # Multiple separate first-attempt manual runs are fine: each must prove
        # this same immutable main source. Reruns never qualify.
        return candidates[0]

    aggregate, mobile_run, _ = authenticated_check(MOBILE_CHECK_NAME, {"push", "workflow_dispatch", "merge_group"})
    proof = {
        "schema_version": 1,
        "repository": repository,
        "source_sha": source_sha,
        "current_main": {
            "branch": "main",
            "sha": current_main_sha,
            "source_sha_is_ancestor_of_current_main": not hotfix,
        },
        "mobile_aggregate": {
            "check_name": aggregate["name"],
            "workflow_name": mobile_run["name"],
            "workflow_path": mobile_run["path"],
            "event": mobile_run["event"],
            "status": aggregate["status"],
            "conclusion": aggregate["conclusion"],
            "run_attempt": mobile_run["run_attempt"],
            "head_branch": mobile_run["head_branch"],
            "head_sha": mobile_run["head_sha"],
            "repository": repository,
        },
    }
    if hotfix:
        proof["patch_base"] = {"sha": patch_base, "is_ancestor_of_current_main": True, "is_ancestor_of_source": True}
    else:
        proof["release_eligibility"] = {
            "workflow_name": release["name"],
            "workflow_path": release["path"],
            "event": release["event"],
            "status": release["status"],
            "conclusion": release["conclusion"],
            "run_attempt": release["run_attempt"],
            "head_branch": release["head_branch"],
            "head_sha": release["head_sha"],
            "repository": repository,
        }
    mobile_head_repository = mobile_run.get("head_repository")
    if isinstance(mobile_head_repository, dict) and isinstance(mobile_head_repository.get("full_name"), str):
        proof["mobile_aggregate"]["head_repository"] = mobile_head_repository["full_name"]
    if platform == "android":
        check, run, step = authenticated_check(ANDROID_CHECK_NAME, {"push", "workflow_dispatch", "merge_group"})
        proof["android_acceptance"] = {
            "check_name": check["name"],
            "workflow_name": run["name"],
            "workflow_path": run["path"],
            "event": run["event"],
            "status": check["status"],
            "conclusion": check["conclusion"],
            "run_attempt": run["run_attempt"],
            "head_branch": run["head_branch"],
            "head_sha": run["head_sha"],
            "repository": repository,
        }
        if step is not None:
            proof["android_acceptance"]["emulator_step"] = step
        android_head_repository = run.get("head_repository")
        if isinstance(android_head_repository, dict) and isinstance(android_head_repository.get("full_name"), str):
            proof["android_acceptance"]["head_repository"] = android_head_repository["full_name"]
    validate_admission(proof, sha=source_sha, repository=repository, platform=platform, patch_base=patch_base)
    return proof


def github_getter(token: str) -> JsonGetter:
    if not token:
        raise AdmissionCollectionError("a read-only GitHub token is required")

    def get(path: str) -> dict[str, Any]:
        request = urllib.request.Request(
            API_ROOT + path,
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {token}",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                value = json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, json.JSONDecodeError) as error:
            raise AdmissionCollectionError(f"GitHub admission read failed: {error}") from error
        if not isinstance(value, dict):
            raise AdmissionCollectionError("GitHub admission response is not an object")
        return value

    return get


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", default=EXPECTED_REPOSITORY)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--token", required=True)
    parser.add_argument("--platform", choices=("ios", "android"), default="ios")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--patch-base",
        help="Shorebird patches only: the store build's source SHA; admits a release/ota-* hotfix source.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        proof = collect_from_github(
            github_getter(args.token),
            repository=args.repository,
            source_sha=args.sha,
            platform=args.platform,
            patch_base=args.patch_base,
        )
        args.output.write_text(json.dumps(proof, sort_keys=True), encoding="utf-8")
    except (AdmissionCollectionError, OSError) as error:
        print(f"mobile release admission collection failed: {error}", file=sys.stderr)
        return 1
    print(f"mobile release admission proof written: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
