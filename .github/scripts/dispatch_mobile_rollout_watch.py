#!/usr/bin/env python3
"""Start one Codemagic `mobile-rollout-advance` run on main.

Dispatched every ~4 hours by `.github/workflows/mobile_rollout_watch.yml`.
The advance mode of `app/scripts/mobile_daily_train.py` (`TRAIN_ADVANCE_ROLLOUTS=true`)
never submits or stages a new candidate: on every tick it evaluates the unified
health gate (Play Vitals crash/ANR + Crashlytics BQ + reweighted capture health)
for any live rollout on iOS and Android independently:
- Confirmed regression breach -> immediately AUTO-HALT (Play) / AUTO-PAUSE (App Store Connect).
- Transient read error -> HOLD in place (never false-halt).
- Healthy & observation window elapsed -> advance one ladder hop (Android 10%->50%->100%
  every 4h; iOS phased -> 100% after 6h).

Because the production train runs 2x/week (Tue/Thu) and each advance tick runs
the deterministic health gate directly, there is no global 26-hour cross-platform
ladder freeze.
"""

from __future__ import annotations

import argparse
import os
import sys

from dispatch_mobile_daily_train import BUILDS_API, PLATFORMS, SKIP_PIN, DispatchError, _api_post, rollout_settings, wait_for_build

WORKFLOW_ID = "mobile-rollout-advance"
WATCH_STEP = "Advance the live rollouts along the exposure ladder"


def build_payload(
    app_id: str,
    *,
    dry_run: bool,
    branch: str = "main",
    platform: str = "both",
    capture_health_override: str = "",
) -> dict:
    """Codemagic drops the whole variables object on an empty string, so every value is non-empty."""
    if not app_id:
        raise DispatchError("Codemagic app id is required")
    variables = {"TRAIN_ADVANCE_ROLLOUTS": "true", "TRAIN_DRY_RUN": "true" if dry_run else "false"}
    variables.update(rollout_settings())
    if platform != "both":
        if platform not in PLATFORMS:
            raise DispatchError("advance platform must be ios, android, or both")
        variables["TRAIN_PLATFORM"] = platform
        for excluded in PLATFORMS:
            if excluded != platform:
                variables[f"TRAIN_PIN_{excluded.upper()}"] = SKIP_PIN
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
) -> str:
    response = _api_post(
        BUILDS_API,
        token,
        build_payload(
            app_id,
            dry_run=dry_run,
            platform=platform,
            capture_health_override=capture_health_override,
        ),
    )
    build_id = response.get("buildId")
    if not isinstance(build_id, str) or not build_id:
        raise DispatchError("Codemagic did not return a buildId")
    return build_id


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-id", required=True)
    parser.add_argument("--dry-run", choices=("true", "false"), default="false")
    parser.add_argument("--platform", choices=("ios", "android", "both"), default="both")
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
    try:
        build_id = dispatch(
            args.app_id,
            token,
            dry_run=args.dry_run == "true",
            platform=args.platform,
            capture_health_override=args.capture_health_override,
        )
        print(f"mobile-rollout-advance platform={args.platform} dry_run={args.dry_run} build={build_id}")
        print(f"https://codemagic.io/app/{args.app_id}/build/{build_id}", flush=True)
        return wait_for_build(build_id, token, step_name=WATCH_STEP, timeout_minutes=120)
    except DispatchError as error:
        print(f"mobile-rollout-advance failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
