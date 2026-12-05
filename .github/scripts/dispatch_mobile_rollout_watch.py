#!/usr/bin/env python3
"""Start one Codemagic `mobile-rollout-advance` run on main.

Codemagic schedules exist only in its UI, so the intraday exposure ladder is
advanced through the GitHub cron in .github/workflows/mobile_rollout_watch.yml,
which dispatches this every ~4 hours between the operator gate's daily train
runs. The advance mode of app/scripts/mobile_daily_train.py (TRAIN_ADVANCE_
ROLLOUTS=true) never submits or stages a candidate: it only moves the already-
released rollouts along the ladder — the iOS phased rollout jumps to 100% after
its 12-hour observation window (never while PAUSED in App Store Connect), the
Android staged rollout takes its next hop (1% -> 10% -> 50% -> 100%) after its
4-hour window.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from dispatch_mobile_daily_train import BUILDS_API, PIN_RE, PLATFORMS, SKIP_PIN, DispatchError, _api_post

WORKFLOW_ID = "mobile-rollout-advance"
# Clock-driven advancement must stop when the daily health gate goes RED or dies;
# allow the daily GREEN gate receipt two hours of scheduling slack.
GATE_RECEIPT_MAX_AGE = timedelta(hours=26)
# The daily workflow's run-name records its inputs in the Actions runs API.
LEGACY_RUN_TITLE = "Mobile daily train"
GATE_RUN_TITLE = re.compile(r"Mobile daily train scope=(legacy|both|ios|android) dry-run=(true|false)(?: ios-pin=(.+))?")


@dataclass(frozen=True)
class GateReceipt:
    created_at: datetime
    platform: str
    ios_pin: str = ""


def _gate_runs(query: list[str]) -> list[dict]:
    repository = os.environ.get("GITHUB_REPOSITORY", "BasedHardware/omi")
    try:
        result = subprocess.run(
            [
                "gh",
                "api",
                "--method",
                "GET",
                f"repos/{repository}/actions/workflows/mobile_daily_train.yml/runs",
                *query,
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
        payload = json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as error:
        raise DispatchError("GitHub daily gate receipt lookup failed") from error
    runs = payload.get("workflow_runs") if isinstance(payload, dict) else None
    if not isinstance(runs, list):
        raise DispatchError("GitHub daily gate receipt response is malformed")
    return runs


def latest_gate_receipt() -> GateReceipt | None:
    # Only an explicit live receipt can refresh the gate. Look past dry
    # and pre-scope runs in this bounded list of successful main runs.
    runs = _gate_runs(["-f", "branch=main", "-f", "status=success", "-f", "per_page=20"])
    for run in runs:
        if not isinstance(run, dict) or run.get("head_branch") != "main" or run.get("conclusion") != "success":
            raise DispatchError("GitHub daily gate receipt is not a successful main run")
        title = run.get("display_title")
        if title == LEGACY_RUN_TITLE:
            # The previous workflow used this exact title for live and dry runs.
            continue
        scope = GATE_RUN_TITLE.fullmatch(title) if isinstance(title, str) else None
        if scope is None:
            raise DispatchError("GitHub daily gate receipt scope is malformed")
        platform, dry_run, raw_pin = scope.groups()
        pin = PIN_RE.fullmatch(raw_pin) if raw_pin and platform in ("ios", "both") else None
        if dry_run == "true":
            continue
        if platform == "legacy":
            platform = "both"
        try:
            created_at = datetime.fromisoformat(run["created_at"].replace("Z", "+00:00"))
        except (KeyError, AttributeError, TypeError, ValueError) as error:
            raise DispatchError("GitHub daily gate receipt created_at is malformed") from error
        if created_at.tzinfo is None:
            raise DispatchError("GitHub daily gate receipt created_at has no timezone")
        return GateReceipt(created_at, platform, "/".join(pin.groups()) if pin else "")
    return None


def latest_gate_run() -> str:
    """Describe the newest main train run, whatever its conclusion.

    Freeze diagnostics only: this distinguishes "the dispatcher stopped
    dispatching" (no runs at all) from "the train is running and failing"
    (conclusion failure) from "the train keeps succeeding but the receipt is
    stale". It never raises; a failed lookup degrades to "unavailable" so the
    freeze itself is still reported.
    """
    try:
        runs = _gate_runs(["-f", "branch=main", "-f", "per_page=1"])
    except DispatchError:
        return "latest run: unavailable"
    if not runs:
        return "latest run: none"
    run = runs[0]
    if not isinstance(run, dict) or run.get("head_branch") != "main":
        return "latest run: unexpected"
    try:
        created_at = datetime.fromisoformat(str(run["created_at"]).replace("Z", "+00:00"))
    except (KeyError, TypeError, ValueError):
        return "latest run: malformed"
    conclusion = run.get("conclusion")
    state = conclusion if isinstance(conclusion, str) and conclusion else (run.get("status") or "unknown")
    return f"latest run: {state} at {created_at.isoformat()}"


def build_payload(
    app_id: str, *, dry_run: bool, branch: str = "main", platform: str = "both", capture_health_override: str = "",
    ios_pin: str = "", canary_only: bool = False,
) -> dict:
    """Codemagic drops the whole variables object on an empty string, so every value is non-empty."""
    if not app_id:
        raise DispatchError("Codemagic app id is required")
    variables = {"TRAIN_ADVANCE_ROLLOUTS": "true", "TRAIN_DRY_RUN": "true" if dry_run else "false"}
    if platform != "both":
        if platform not in PLATFORMS:
            raise DispatchError("advance platform must be ios, android, or both")
        variables["TRAIN_PLATFORM"] = platform
        for excluded in PLATFORMS:
            if excluded != platform:
                variables[f"TRAIN_PIN_{excluded.upper()}"] = SKIP_PIN
    if ios_pin:
        if platform not in ("ios", "both") or not PIN_RE.fullmatch(ios_pin):
            raise DispatchError("TestFlight retry requires an exact iOS gate pin")
        variables["TRAIN_IOS_CANARY_PIN"] = ios_pin
    if canary_only:
        if platform != "ios" or not ios_pin:
            raise DispatchError("a canary-only run requires an exact iOS gate pin and iOS scope")
        variables["TRAIN_IOS_CANARY_ONLY"] = "true"
        # A Codemagic checkout predating canary-only mode must exit before
        # touching the rollout ladder.
        variables["TRAIN_PIN_IOS"] = SKIP_PIN
    if capture_health_override.strip():
        # One-shot: lets this run's hops past a capture-health HOLD, with the reason in the log.
        variables["TRAIN_CAPTURE_HEALTH_OVERRIDE"] = capture_health_override.strip()
    return {
        "appId": app_id,
        "workflowId": WORKFLOW_ID,
        "branch": branch,
        "environment": {"variables": variables},
    }


def dispatch(
    app_id: str, token: str, *, dry_run: bool, platform: str = "both", capture_health_override: str = "",
    ios_pin: str = "", canary_only: bool = False,
) -> str:
    response = _api_post(
        BUILDS_API,
        token,
        build_payload(
            app_id, dry_run=dry_run, platform=platform, capture_health_override=capture_health_override,
            ios_pin=ios_pin, canary_only=canary_only,
        ),
    )
    build_id = response.get("buildId")
    if not isinstance(build_id, str) or not build_id:
        raise DispatchError(f"Codemagic did not return a buildId: {response}")
    return build_id


def _summarize(lines: list[str]) -> None:
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as output:
            output.write("\n".join(lines) + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-id", required=True)
    parser.add_argument("--dry-run", choices=("true", "false"), default="false")
    parser.add_argument(
        "--capture-health-override",
        default="",
        help="reason to advance past a capture-health HOLD for this run only (empty = no override)",
    )
    parser.add_argument(
        "--gate-freeze-override",
        default="",
        help=(
            "reason to advance although no daily train succeeded in the last 26h "
            "(empty = freeze). Operator recovery path when the dispatcher is "
            "paused; the reason is logged and summarized"
        ),
    )
    args = parser.parse_args(argv)
    try:
        receipt = latest_gate_receipt()
        ios_pin = receipt.ios_pin if receipt and receipt.created_at <= datetime.now(timezone.utc) else ""
        canary_only = False
        frozen = receipt is None or not timedelta(0) <= datetime.now(timezone.utc) - receipt.created_at <= GATE_RECEIPT_MAX_AGE
        if frozen:
            last = receipt.created_at.isoformat() if receipt is not None else "never"
            reason = (
                f"LADDER FROZEN: no verified live mobile_daily_train run in the last 26h "
                f"(last success: {last}; {latest_gate_run()})"
            )
            override = args.gate_freeze_override.strip()
            if not override:
                print(reason)
                print(f"::error::{reason}", file=sys.stderr)
                _summarize([reason, "", "Release exposure cannot advance until a live daily train dispatch succeeds. Recovery is documented in .github/agent-docs/mobile-release-process.md (Ladder liveness)."])
                # A frozen ladder means the release pipeline is not advancing. Failing
                # the scheduled run is what makes that visible; a green run that did
                # nothing is how 1.0.587 sat at 10% for two days unnoticed.
                if not ios_pin:
                    return 1
                # A late Apple beta approval can be reconciled while the
                # exposure ladder stays frozen. The receiver rechecks the
                # pin against the current App Store attachment and brakes.
                canary_only = True
            else:
                notice = f"LADDER FROZEN OVERRIDDEN: {override} ({last})"
                print(notice)
                print(f"::warning::{notice}", file=sys.stderr)
        token = os.environ.get("CODEMAGIC_API_TOKEN", "")
        if not token:
            print("CODEMAGIC_API_TOKEN is required", file=sys.stderr)
            return 1
        platform = "ios" if canary_only else receipt.platform if receipt is not None else "both"
        build_id = dispatch(
            args.app_id,
            token,
            dry_run=args.dry_run == "true",
            platform=platform,
            capture_health_override=args.capture_health_override,
            ios_pin=ios_pin,
            canary_only=canary_only,
        )
    except DispatchError as error:
        print(f"dispatch failed: {error}", file=sys.stderr)
        return 1
    if canary_only:
        print(f"TestFlight retry only for {ios_pin}; rollout ladder remains frozen")
    print(f"mobile-rollout-advance platform={platform} dry_run={args.dry_run} build={build_id}")
    print(f"https://codemagic.io/app/{args.app_id}/build/{build_id}")
    return 1 if canary_only else 0


if __name__ == "__main__":
    raise SystemExit(main())
