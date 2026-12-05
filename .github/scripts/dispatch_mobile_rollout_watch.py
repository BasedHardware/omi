#!/usr/bin/env python3
"""Start one Codemagic `mobile-rollout-advance` run on main.

Dispatched every ~4 hours by `.github/workflows/mobile_rollout_watch.yml`.
The advance mode of `app/scripts/mobile_daily_train.py` (`TRAIN_ADVANCE_ROLLOUTS=true`)
never submits or stages a new candidate: on every tick it evaluates the unified
health gate (Play Vitals crash/ANR + Crashlytics BQ + reweighted capture health)
for any live rollout on iOS and Android independently:
- Confirmed regression breach -> immediately AUTO-HALT (Play) / AUTO-PAUSE (App Store Connect).
- Transient read error -> HOLD in place (never false-halt).
- Healthy & observation window elapsed -> advance one ladder hop (Android 1%->10%->50%->100%
  every 4h; iOS phased -> 100% after 12h).

Because the production train runs 2x/week (Tue/Thu) and each advance tick runs
the deterministic health gate directly, there is no global 26-hour cross-platform
ladder freeze. Best-effort recovery of the latest `ios-pin=...` from the most
recent successful live `mobile_daily_train.yml` run preserves SCA-6858
TestFlight Everyone canary retries without ever blocking or freezing rollouts.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys

from dispatch_mobile_daily_train import BUILDS_API, PIN_RE, PLATFORMS, SKIP_PIN, DispatchError, _api_post

WORKFLOW_ID = "mobile-rollout-advance"
IOS_PIN_IN_TITLE_RE = re.compile(r"\bios-pin=([0-9]+\.[0-9]+\.[0-9]+/[1-9][0-9]*)\b")


def latest_ios_canary_pin() -> str:
    """Best-effort lookup of the latest live `ios-pin=X.Y.Z/build` for SCA-6858 retries.

    Never raises or freezes the rollout ladder: if GitHub is unavailable or the
    newest live train run carries no `ios-pin`, returns "".
    """
    repository = os.environ.get("GITHUB_REPOSITORY", "BasedHardware/omi")
    try:
        result = subprocess.run(
            [
                "gh",
                "api",
                "--method",
                "GET",
                f"repos/{repository}/actions/workflows/mobile_daily_train.yml/runs",
                "-f",
                "branch=main",
                "-f",
                "status=success",
                "-f",
                "per_page=10",
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=20,
        )
        runs = (json.loads(result.stdout) or {}).get("workflow_runs") or []
    except Exception:  # noqa: BLE001 - best-effort only; never blocks rollout watch
        return ""
    for run in runs:
        if not isinstance(run, dict) or run.get("conclusion") != "success":
            continue
        title = str(run.get("display_title") or "")
        if "dry-run=true" in title or "mode=promote-beta" in title:
            continue
        match = IOS_PIN_IN_TITLE_RE.search(title)
        if match:
            return match.group(1)
    return ""


def build_payload(
    app_id: str,
    *,
    dry_run: bool,
    branch: str = "main",
    platform: str = "both",
    capture_health_override: str = "",
    ios_pin: str = "",
    canary_only: bool = False,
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
        if not PIN_RE.fullmatch(ios_pin):
            raise DispatchError(f"ios_pin must be X.Y.Z/build (got {ios_pin!r})")
        variables["TRAIN_IOS_CANARY_PIN"] = ios_pin.strip()
    if canary_only:
        variables["TRAIN_IOS_CANARY_ONLY"] = "true"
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
    app_id: str,
    token: str,
    *,
    dry_run: bool,
    platform: str = "both",
    capture_health_override: str = "",
    ios_pin: str = "",
    canary_only: bool = False,
) -> str:
    response = _api_post(
        BUILDS_API,
        token,
        build_payload(
            app_id,
            dry_run=dry_run,
            platform=platform,
            capture_health_override=capture_health_override,
            ios_pin=ios_pin,
            canary_only=canary_only,
        ),
    )
    build_id = response.get("buildId")
    if not isinstance(build_id, str) or not build_id:
        raise DispatchError(f"Codemagic did not return a buildId: {response}")
    return build_id


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-id", required=True)
    parser.add_argument("--dry-run", choices=("true", "false"), default="false")
    parser.add_argument("--platform", choices=("ios", "android", "both"), default="both")
    parser.add_argument("--ios-pin", default="", help="Optional SCA-6858 TestFlight canary retry pin (X.Y.Z/build)")
    parser.add_argument(
        "--capture-health-override",
        default="",
        help="reason to advance past a capture-health HOLD for this run only (empty = no override)",
    )
    args = parser.parse_args(argv)
    token = os.environ.get("CODEMAGIC_API_TOKEN", "")
    if not token:
        print("CODEMAGIC_API_TOKEN is required", file=sys.stderr)
        return 1
    ios_pin = args.ios_pin.strip() or (latest_ios_canary_pin() if args.platform in ("ios", "both") else "")
    try:
        build_id = dispatch(
            args.app_id,
            token,
            dry_run=args.dry_run == "true",
            platform=args.platform,
            capture_health_override=args.capture_health_override,
            ios_pin=ios_pin,
        )
    except DispatchError as error:
        print(f"dispatch failed: {error}", file=sys.stderr)
        return 1
    print(f"mobile-rollout-advance platform={args.platform} dry_run={args.dry_run} build={build_id}")
    print(f"https://codemagic.io/app/{args.app_id}/build/{build_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
