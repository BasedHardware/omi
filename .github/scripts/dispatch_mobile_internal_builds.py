#!/usr/bin/env python3
"""Decide and dispatch internal mobile builds.

App changes land on main in bursts, and a build per merge is mostly wasted: the earlier one is
superseded minutes later. Codemagic's own triggering has no rate limit, so the push trigger is
replaced by this: a three-hourly batch that builds only when app code actually changed, plus an
immediate build for an allowlisted author who needs their own change on a device now.
"""

from __future__ import annotations

import argparse
import http.client
import io
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
import zipfile
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

from mobile_distribution import (
    PLAY_REVIEW_MODE_KEY, SETTLED_STATUSES, _verified_pin, is_baseline_eligible, normalize_codemagic_build,
)

BUILDS_API = "https://api.codemagic.io/builds"
MOBILE_WORKFLOWS = ("ios-internal-auto", "android-internal-auto")
ANDROID_WORKFLOW = "android-internal-auto"
WORKFLOW_PLATFORMS = {"ios-internal-auto": "ios", ANDROID_WORKFLOW: "android"}
APP_PATHS = ("app/",)
# Release automation and agent instructions do not affect the binary. A new
# archive would give an unchanged iOS app a fresh TestFlight soak window.
BATCH_PATHS = (
    *APP_PATHS,
    ":(exclude,literal)app/AGENTS.md",
    ":(exclude,literal)app/scripts/mobile_daily_train.py",
    ":(exclude,literal)app/scripts/mobile_release_health.py",
    ":(exclude,literal)app/scripts/mobile_release_health_test.py",
)
GITHUB_ACTIONS_API = "https://api.github.com/repos/BasedHardware/omi/actions"
GITHUB_ANDROID_WORKFLOW = "android_internal_build.yml"
GITHUB_ANDROID_RUNS = f"/workflows/{GITHUB_ANDROID_WORKFLOW}"
ANDROID_RUN_TITLE_PREFIX = "Android internal "
ANDROID_BUILD_JOB = "Build and publish Android internal"
ANDROID_RECEIPT_STEP = "Record Android internal distribution"
ANDROID_HELD_STEP = "Announce held Play review"


class DispatchError(Exception):
    pass


def normalized_actors(raw: Optional[str]) -> set[str]:
    return {actor.strip().lower() for actor in (raw or "").split(",") if actor.strip()}


def decide_dispatch(
    *,
    event: str,
    actor: str,
    commit_authors: Iterable[str],
    instant_actors: set[str],
    has_pending_app_commits: bool,
) -> tuple[bool, str]:
    """Return whether to dispatch now, and the reason recorded in the run summary."""
    if event == "workflow_dispatch":
        return True, "manual"

    if event == "push":
        who = {actor.lower()} | {author.lower() for author in commit_authors}
        if who & instant_actors:
            return True, "instant-actor"
        return False, "batched: the three-hourly run picks this up"

    if event == "schedule":
        if has_pending_app_commits:
            return True, "batch: app changes since the last build"
        return False, "no app changes since the last build"

    return False, f"unsupported event {event}"


def _api_get(url: str, token: str, *, timeout: float = 30) -> dict[str, Any]:
    request = urllib.request.Request(url)
    request.add_unredirected_header("x-auth-token", token)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode())
    except (OSError, ValueError, http.client.HTTPException) as error:
        raise DispatchError(f"Codemagic API read failed: {error}") from error
    if not isinstance(payload, dict):
        raise DispatchError("Codemagic API read returned a malformed object")
    return payload


def _api_post(url: str, token: str, payload: dict[str, Any]) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "x-auth-token": token},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            result = json.loads(response.read().decode())
    except (OSError, ValueError, http.client.HTTPException) as error:
        raise DispatchError(f"Codemagic API dispatch failed: {error}") from error
    if not isinstance(result, dict):
        raise DispatchError("Codemagic API dispatch returned a malformed object")
    return result


def _github_request(
    path: str, token: str, payload: Optional[dict[str, Any]] = None
) -> dict[str, Any]:
    request = urllib.request.Request(
        GITHUB_ACTIONS_API + path,
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2026-03-10"},
    )
    request.add_unredirected_header("Authorization", f"Bearer {token}")
    if payload is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            result = {} if response.status == 204 else json.load(response)
    except (OSError, ValueError, http.client.HTTPException) as error:
        raise DispatchError(f"GitHub Actions API request failed: {error}") from error
    if not isinstance(result, dict):
        raise DispatchError("GitHub Actions API returned a malformed object")
    return result


def last_github_android_build(token: str) -> tuple[Optional[str], Optional[str]]:
    """Find the latest exact Android source pin with a successful distribution receipt."""
    result = _github_request(
        f"{GITHUB_ANDROID_RUNS}/runs?branch=main&event=workflow_dispatch&status=success&per_page=30",
        token,
    )
    runs = result.get("workflow_runs")
    if not isinstance(runs, list):
        raise DispatchError("GitHub Actions API did not return workflow runs")
    for run in sorted(runs, key=lambda item: str(item.get("created_at") or ""), reverse=True):
        if (
            run.get("head_branch") != "main"
            or run.get("event") != "workflow_dispatch"
            or run.get("conclusion") != "success"
        ):
            continue
        title = run.get("display_title") or ""
        source_sha = title.removeprefix(ANDROID_RUN_TITLE_PREFIX)
        run_id, attempt = run.get("id"), run.get("run_attempt")
        if (
            source_sha == title
            or not valid_source_sha(source_sha)
            or not isinstance(run_id, int)
            or not isinstance(attempt, int)
        ):
            continue
        # head_sha is the workflow ref, which can differ from the built source.
        # Skipped jobs can show a successful run, so require the receipt step.
        jobs = _github_request(f"/runs/{run_id}/attempts/{attempt}/jobs", token).get("jobs")
        if not isinstance(jobs, list):
            raise DispatchError("GitHub Actions API did not return attempt jobs")
        for job in jobs:
            if job.get("name") != ANDROID_BUILD_JOB or job.get("conclusion") != "success":
                continue
            steps = {step.get("name"): step.get("conclusion") for step in job.get("steps", [])}
            if steps.get(ANDROID_RECEIPT_STEP) != "success":
                continue
            held = steps.get(ANDROID_HELD_STEP)
            if held in ("success", "skipped"):
                return source_sha, "held" if held == "success" else "normal"
    return None, None


def dispatch_github_android(token: str, branch: str, source_sha: str) -> Optional[int]:
    if branch != "main" or not valid_source_sha(source_sha):
        raise DispatchError("Android GitHub Actions dispatch requires main and an exact source SHA")
    result = _github_request(
        f"{GITHUB_ANDROID_RUNS}/dispatches", token, {"ref": branch, "inputs": {"source_sha": source_sha}}
    )
    return result.get("workflow_run_id")


def build_sha(build: dict[str, Any]) -> Optional[str]:
    """Return one validated source SHA, ignoring provider display labels."""
    for key in ("commit", "commitId", "commitHash"):
        value = build.get(key)
        if isinstance(value, dict):
            value = value.get("hash") or value.get("sha")
        if isinstance(value, str) and valid_source_sha(value.strip()):
            return value.strip()
    return None


def newest_built(builds: Iterable[dict[str, Any]], *, platform: str = "ios") -> Optional[dict[str, Any]]:
    """Newest build with verified platform distribution.

    The API's ordering is not part of any contract we rely on elsewhere, and reading the wrong
    build here would compare against an old commit and dispatch on every scheduled run.  Platform
    evidence is required because a provider can report a finished build after a store task fails.
    ``is_baseline_eligible`` consumes the Omi-normalized evidence contract; raw provider records
    without that adapter output remain ineligible rather than being interpreted heuristically.
    """
    candidates = [
        (str(b.get("createdAt") or ""), sha, b)
        for b in builds
        if isinstance(b, dict) and (sha := build_sha(b)) and is_baseline_eligible(b, platform=platform)
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda item: item[:2])[2]


def newest_built_sha(builds: Iterable[dict[str, Any]], *, platform: str = "ios") -> Optional[str]:
    newest = newest_built(builds, platform=platform)
    return build_sha(newest) if newest is not None else None


def _bundle_mode(artifact: dict, token: str) -> str | None:
    """Read the small Play receipt from Codemagic's bundled extra artifacts."""
    url = artifact.get("url")
    size = artifact.get("size")
    if (
        not isinstance(url, str)
        or not re.fullmatch(r"https://api[.]codemagic[.]io/artifacts/[a-f0-9-]{36}/[a-f0-9-]{36}/[A-Za-z0-9_-]+[.]zip", url)
        or url.rsplit("/", 1)[1] != artifact.get("name")
        or not isinstance(size, int)
        or not 0 < size <= 65536
    ):
        return None
    request = urllib.request.Request(url)
    request.add_unredirected_header("x-auth-token", token)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            raw = response.read(size + 1)
        if len(raw) != size:
            return None
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            files = [f for f in archive.infolist() if not f.is_dir()]
            if len(files) != 1 or files[0].file_size > 1024:
                return None
            match = re.fullmatch(r"build/play-internal-publish/play-internal-publish-(normal|held)[.]json", files[0].filename)
            if not match:
                return None
            mode = match.group(1)
            receipt = json.loads(archive.read(files[0]))
            if receipt == {"schema": "omi-play-internal-publish/v1", "track": "internal", "mode": mode}:
                return mode
    except (OSError, ValueError, RuntimeError, EOFError, http.client.HTTPException, zipfile.BadZipFile, zlib.error):
        return None
    return None


def active_source(build: dict[str, Any], app_id: str, workflow_id: str) -> str | None:
    """Only defer one scheduled batch. An in-flight build never proves distribution."""
    if (build.get("appId") != app_id or build.get("fileWorkflowId") != workflow_id
            or build.get("branch") != "main" or build.get("tag")
            or build.get("status") not in ("queued", "preparing", "fetching", "building")):
        return None
    try:
        created = datetime.fromisoformat(build["createdAt"].replace("Z", "+00:00"))
        variables = build["dynamicConfig"]["environment"]["variables"]
        pin = variables["OMI_RELEASE_SOURCE_SHA"]
        if not timedelta(0) <= datetime.now(timezone.utc) - created < timedelta(hours=2):
            return None
    except (KeyError, TypeError, AttributeError, ValueError, OverflowError):
        return None
    if (not isinstance(pin, str) or not valid_source_sha(pin)
            or variables != {"OMI_RELEASE_PLATFORM": WORKFLOW_PLATFORMS[workflow_id], "OMI_RELEASE_SOURCE_SHA": pin}
            or not is_ancestor(pin)):
        return None
    diff = subprocess.run(
        ["git", "diff", "--quiet", pin, "HEAD", "--", *APP_PATHS, "codemagic.yaml", ".github/scripts"],
        capture_output=True, check=False,
    )
    return pin if diff.returncode == 0 else None


def last_built(
    app_id: str, workflow_id: str, token: str, *, platform: Optional[str] = None,
    in_flight: dict[str, str] | None = None,
) -> Optional[dict[str, Any]]:
    payload = _api_get(f"{BUILDS_API}?appId={app_id}&workflowId={workflow_id}", token)
    selected_platform = platform or WORKFLOW_PLATFORMS.get(workflow_id)
    if selected_platform is None:
        raise DispatchError(f"unknown mobile workflow {workflow_id}")
    details = []
    for build in payload.get("builds") or []:
        if not isinstance(build, dict):
            continue
        detail = build
        build_id = build.get("_id") or build.get("id")
        if isinstance(build_id, str) and "buildActions" not in build:
            detail_payload = _api_get(f"{BUILDS_API}/{build_id}", token)
            candidate = detail_payload.get("build", detail_payload)
            if isinstance(candidate, dict):
                detail = candidate
        if detail.get("appId", build.get("appId", app_id)) != app_id:
            continue
        if detail.get("branch", build.get("branch", "main")) != "main":
            continue
        if str(detail.get("status")).lower() not in SETTLED_STATUSES:
            if in_flight is not None and workflow_id not in in_flight:
                pin = active_source(detail, app_id, workflow_id)
                if pin:
                    in_flight[workflow_id] = pin
            continue
        details.append(detail)
    # Stop after the newest eligible timestamp instead of fetching every old ZIP.
    candidates = []
    for detail in sorted(details, key=lambda row: str(row.get("createdAt") or ""), reverse=True):
        if candidates and candidates[0].get("createdAt") != detail.get("createdAt"):
            break
        normalized = normalize_codemagic_build(
            detail, platform=selected_platform, workflow_id=workflow_id,
            read_bundle_mode=lambda artifact: _bundle_mode(artifact, token),
        )
        if is_baseline_eligible(normalized, platform=selected_platform):
            candidates.append(normalized)
    return newest_built(candidates, platform=selected_platform)


def is_ancestor(sha: str) -> bool:
    result = subprocess.run(
        ["git", "merge-base", "--is-ancestor", sha, "HEAD"], capture_output=True, check=False
    )
    return result.returncode == 0


def app_commits_since(sha: Optional[str]) -> list[str]:
    """List commits affecting scheduled builds. Missing baselines leave HEAD pending."""
    if not sha:
        return ["HEAD"]
    if not is_ancestor(sha):
        # A rewritten or rewound main leaves a baseline off this history; the range would read
        # empty and skip a batch that is genuinely pending.
        return ["HEAD"]
    revision_range = f"{sha}..HEAD"
    result = subprocess.run(
        ["git", "log", "--format=%H", revision_range, "--", *BATCH_PATHS],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        # An unknown SHA (force-push, pruned history) must not silently stop builds.
        return ["HEAD"]
    return [line for line in result.stdout.split() if line]


def ios_beta_wait(app_id: str, token: str) -> str | None:
    """Defer a duplicate archive only while a sibling is still in Beta App Review."""
    if not os.environ.get("APP_STORE_CONNECT_ISSUER_ID"):
        return None
    (latest,) = _api_get(f"{BUILDS_API}?appId={app_id}&workflowId=ios-internal-auto&limit=1", token)["builds"]
    if (latest["appId"] != app_id or latest["fileWorkflowId"] != "ios-internal-auto"
            or latest["branch"] != "main" or latest["status"] != "finished"):
        return None
    (task,) = latest["appStoreConnectTasks"]
    if (task["name"] != "App Store Connect distribution" or task["status"] != "failed"
            or task["buildId"] != latest["_id"]):
        return None
    if not latest["dynamicConfig"]["environment"]["variables"].get("OMI_RELEASE_SOURCE_SHA"):
        return None
    pin = _verified_pin(latest, "ios", latest["buildActions"])
    if not pin or not is_ancestor(pin) or subprocess.run(
        ["git", "diff", "--quiet", pin, "HEAD", "--", "app", "codemagic.yaml"]
    ).returncode:
        return None
    (ipa,) = [item for item in latest["artefacts"] if item["type"] == "ipa"]
    version, number = ipa["version"], ipa["versionCode"]
    if not re.fullmatch(r"[0-9]+[.][0-9]+[.][0-9]+", version) or not re.fullmatch(r"[1-9][0-9]*", number):
        return None

    scripts = str(Path(__file__).resolve().parents[2] / "app" / "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    import mobile_daily_train as train

    status, payload = train._asc_rest_json(
        "GET", f"/v1/builds?filter[app]={train.APP_ID}&filter[preReleaseVersion.platform]=IOS"
        "&sort=-uploadedDate&limit=25&include=preReleaseVersion,buildBetaDetail",
    )
    if status != 200:
        return None
    return _waiting_for_sibling(payload, version, number)


def _waiting_for_sibling(payload: dict, version: str, number: str) -> str | None:
    included = {(r["type"], r["id"]): r["attributes"] for r in payload["included"]}
    builds = payload["data"]
    current = builds[0]
    attrs = current["attributes"]
    release = current["relationships"]["preReleaseVersion"]["data"]["id"]
    if (included["preReleaseVersions", release]["version"] != version or attrs["version"] != number
            or attrs["processingState"] != "VALID" or attrs["expired"] is not False):
        return None

    def detail(row):
        return included["buildBetaDetails", row["relationships"]["buildBetaDetail"]["data"]["id"]]

    if (detail(current)["internalBuildState"] != "IN_BETA_TESTING"
            or detail(current)["externalBuildState"] != "READY_FOR_BETA_SUBMISSION"):
        return None
    for other in builds[1:]:
        if (other["relationships"]["preReleaseVersion"]["data"]["id"] == release
                and other["id"] != current["id"] and other["attributes"]["version"] != number
                and other["attributes"]["expired"] is False
                and other["attributes"]["processingState"] == "VALID"
                and detail(other)["externalBuildState"] in ("WAITING_FOR_BETA_REVIEW", "IN_BETA_REVIEW")):
            return f"{version}/{number}"
    return None


def valid_source_sha(source_sha: str) -> bool:
    return bool(source_sha and len(source_sha) == 40 and all(c in "0123456789abcdef" for c in source_sha))


def source_identity_matches(evaluated_sha: str, checkout_sha: str) -> bool:
    """Require the workflow's evaluated commit to be the checked-out commit."""
    return valid_source_sha(evaluated_sha) and valid_source_sha(checkout_sha) and evaluated_sha == checkout_sha


def dispatch(app_id: str, workflow_id: str, token: str, branch: str, source_sha: str) -> str:
    """Dispatch a branch build carrying a checked-out source pin.

    Codemagic accepts a branch plus custom environment variables, but not a commit
    parameter. Before any build work the workflow runs app/scripts/checkout_release_source_pin.sh,
    which checks out this pin when the cloned tip still contains it (main moving
    during the dispatch-to-clone window) and fails closed otherwise, so it never
    silently builds a newer tip.
    """
    if not valid_source_sha(source_sha):
        raise DispatchError("evaluated source SHA must be 40 lowercase hexadecimal characters")
    result = _api_post(
        BUILDS_API,
        token,
        {
            "appId": app_id,
            "workflowId": workflow_id,
            "branch": branch,
            "environment": {
                "variables": {
                    "OMI_RELEASE_SOURCE_SHA": source_sha,
                    "OMI_RELEASE_PLATFORM": WORKFLOW_PLATFORMS.get(workflow_id, ""),
                }
            },
        },
    )
    build_id = result.get("buildId")
    if not isinstance(build_id, str) or not build_id:
        raise DispatchError("Codemagic API dispatch did not return a buildId")
    return build_id


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--event", required=True)
    parser.add_argument("--actor", default="")
    parser.add_argument("--commit-authors", default="")
    parser.add_argument("--branch", default="main")
    parser.add_argument("--source-sha", required=True, help="exact commit evaluated by this workflow")
    parser.add_argument("--app-id", required=True)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    token = os.environ.get("CODEMAGIC_API_TOKEN", "")
    instant_actors = normalized_actors(os.environ.get("MOBILE_INSTANT_BUILD_ACTORS"))
    direct_android = os.environ.get("ANDROID_INTERNAL_BUILD_DIRECT_GHA") == "true"
    github_token = os.environ.get("GITHUB_TOKEN", "")
    android_paused = os.environ.get("ANDROID_INTERNAL_BUILD_PAUSED") == "true"
    workflows = [w for w in MOBILE_WORKFLOWS if not (android_paused and w == ANDROID_WORKFLOW)]
    if android_paused:
        print("android-internal-auto paused by ANDROID_INTERNAL_BUILD_PAUSED")

    # Per workflow: iOS and Android drift apart whenever one is built on its own, and a shared
    # baseline would let the newer platform suppress the other's build.
    in_flight: dict[str, str] = {}
    pending_by_workflow: dict[str, list[str]] = {}
    android_review_mode: Optional[str] = None
    if args.event == "schedule":
        if not token:
            raise DispatchError("CODEMAGIC_API_TOKEN is required to read the last built commit")
        for workflow_id in workflows:
            if direct_android and workflow_id == ANDROID_WORKFLOW:
                if not github_token:
                    raise DispatchError("GITHUB_TOKEN is required to read the Android GitHub Actions baseline")
                baseline_sha, android_review_mode = last_github_android_build(github_token)
            else:
                baseline = last_built(
                    args.app_id, workflow_id, token, platform=WORKFLOW_PLATFORMS[workflow_id], in_flight=in_flight
                )
                baseline_sha = build_sha(baseline) if baseline else None
                if workflow_id == ANDROID_WORKFLOW and baseline:
                    android_review_mode = baseline.get(PLAY_REVIEW_MODE_KEY)
            pending_by_workflow[workflow_id] = app_commits_since(baseline_sha)

    # Keep pending counts and the distribution baseline intact. Recheck on every batch.
    deferred = None
    if pending_by_workflow.get("ios-internal-auto") and "ios-internal-auto" not in in_flight:
        try:
            deferred = ios_beta_wait(args.app_id, token)
        except Exception as exc:
            print(f"iOS beta wait unconfirmed ({type(exc).__name__}), keeping the scheduled build")
    targets = [
        w for w, commits in pending_by_workflow.items()
        if commits and w not in in_flight and not (deferred and w == "ios-internal-auto")
    ]
    for workflow_id, pin in in_flight.items():
        print(f"{workflow_id} in flight on equivalent mobile inputs: {pin}")
    should, reason = decide_dispatch(
        event=args.event,
        actor=args.actor,
        commit_authors=[a for a in args.commit_authors.split(",") if a.strip()],
        instant_actors=instant_actors,
        has_pending_app_commits=bool(targets),
    )

    if deferred:
        print(f"ios-internal-auto deferred={deferred}: already in internal testing, another build in beta review")
        if not should:
            reason = "waiting for Beta App Review"
    summary = [f"event={args.event}", f"actor={args.actor}", f"dispatch={should}", f"reason={reason}"]
    for workflow_id, commits in pending_by_workflow.items():
        summary.append(f"{workflow_id}_pending={len(commits)}")
    print(" ".join(summary))

    if android_review_mode == "held":
        # The newest Android baseline was published held: it proves the edit
        # committed, but testers cannot
        # install it until the operator presses Send for review in Play
        # Console -> Publishing overview. Say so on every scheduled run so the
        # held distribution cannot stall silently.
        print(
            "android_distribution=held-changes-mode: the settled publish waits on the "
            "Play Console -> Publishing overview -> Send for review press before testers receive it"
        )

    if not should or args.dry_run:
        return 0

    if args.event != "schedule":
        targets = workflows
    if any(not direct_android or target != ANDROID_WORKFLOW for target in targets) and not token:
        raise DispatchError("CODEMAGIC_API_TOKEN is required to dispatch")
    if direct_android and ANDROID_WORKFLOW in targets and (not github_token or args.branch != "main"):
        raise DispatchError("Android GitHub Actions dispatch requires GITHUB_TOKEN on main")
    checkout_sha_result = subprocess.run(
        ["git", "rev-parse", "--verify", "HEAD"], capture_output=True, text=True, check=False
    )
    checkout_sha = checkout_sha_result.stdout.strip()
    if not source_identity_matches(args.source_sha, checkout_sha):
        raise DispatchError("evaluated source SHA does not match the checked-out commit")
    for workflow_id in targets:
        if direct_android and workflow_id == ANDROID_WORKFLOW:
            run_id = dispatch_github_android(github_token, args.branch, args.source_sha)
            run = f" run_id={run_id}" if run_id is not None else ""
            print(f"dispatched workflow={GITHUB_ANDROID_WORKFLOW}{run} source={args.source_sha}")
            continue
        build_id = dispatch(args.app_id, workflow_id, token, args.branch, args.source_sha)
        print(f"dispatched workflow={workflow_id} build_id={build_id} source={args.source_sha}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except DispatchError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        sys.exit(1)
