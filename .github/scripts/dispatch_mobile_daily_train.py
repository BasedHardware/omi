#!/usr/bin/env python3
"""Start one Codemagic `mobile-daily-train` run on main.

The GitHub workflow in .github/workflows/mobile_daily_train.yml dispatches via
the builds API. A scoped live dispatch carries one exact candidate pin
(X.Y.Z/build) per selected platform, and the train parks a platform whose
store candidate no longer matches.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from typing import Any

from dispatch_mobile_internal_builds import BUILDS_API, DispatchError, _api_post

WORKFLOW_ID = "mobile-daily-train"
PIN_RE = re.compile(r"^\s*((?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*))\s*/\s*([1-9][0-9]*)\s*$")
PLATFORMS = ("ios", "android")
SKIP_PIN = "skip"


def _validate_pin(name: str, value: str) -> str:
    """Reject a malformed pin at dispatch time (the train fails closed too, but early is kinder)."""
    if not value or value.strip().lower() == "none" or PIN_RE.fullmatch(value):
        return value
    raise DispatchError(f"{name} must be X.Y.Z/build, none, or empty (got {value!r})")


MODES = ("train", "promote-beta")


def build_payload(
    app_id: str,
    *,
    dry_run: bool,
    branch: str = "main",
    mode: str = "train",
    platform: str = "",
    pin_ios: str = "",
    pin_android: str = "",
    capture_health_override: str = "",
    ios_replacement_reason: str = "",
) -> dict[str, Any]:
    """Codemagic drops the whole variables object on an empty string, so every value is non-empty."""
    if not app_id:
        raise DispatchError("Codemagic app id is required")
    if mode not in MODES:
        raise DispatchError(f"mode must be one of {MODES} (got {mode!r})")
    variables: dict[str, str] = {"TRAIN_DRY_RUN": "true" if dry_run else "false"}
    if mode == "promote-beta":
        variables["TRAIN_PROMOTE_BETA"] = "true"
        return {
            "appId": app_id,
            "workflowId": WORKFLOW_ID,
            "branch": branch,
            "environment": {"variables": variables},
        }
    if platform:
        if platform not in (*PLATFORMS, "both"):
            raise DispatchError("platform must be ios, android, both, or empty")
        variables["TRAIN_PLATFORM"] = platform
    for name, pin in (("ios", pin_ios), ("android", pin_android)):
        key = f"TRAIN_PIN_{name.upper()}"
        if platform and platform not in (name, "both"):
            if pin:
                raise DispatchError(f"pin_{name} supplied for an excluded platform")
            # Older Codemagic recipes can fall back to --platform both. Their
            # pin parser rejects this sentinel before reaching any store write.
            variables[key] = SKIP_PIN
            continue
        if platform and (pin or not dry_run) and not PIN_RE.fullmatch(pin):
            raise DispatchError(f"scoped dispatch requires an exact {name} pin (X.Y.Z/build)")
        if pin:
            variables[key] = _validate_pin(f"pin_{name}", pin)
    if ios_replacement_reason.strip():
        if platform not in ("ios", "both") or not PIN_RE.fullmatch(pin_ios):
            raise DispatchError("an iOS replacement requires a scoped exact iOS pin")
        variables["TRAIN_IOS_REPLACEMENT_REASON"] = ios_replacement_reason.strip()
    if capture_health_override.strip():
        # One-shot: lets this run's rollout hops past a health HOLD.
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
    mode: str = "train",
    platform: str = "",
    pin_ios: str = "",
    pin_android: str = "",
    capture_health_override: str = "",
    ios_replacement_reason: str = "",
) -> str:
    payload = build_payload(
        app_id,
        dry_run=dry_run,
        mode=mode,
        platform=platform,
        pin_ios=pin_ios,
        pin_android=pin_android,
        capture_health_override=capture_health_override,
        ios_replacement_reason=ios_replacement_reason,
    )
    response = _api_post(BUILDS_API, token, payload)
    build_id = response.get("buildId")
    if not isinstance(build_id, str) or not build_id:
        raise DispatchError(f"Codemagic did not return a buildId: {response}")
    return build_id


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-id", required=True)
    parser.add_argument("--dry-run", choices=("true", "false"), default="false")
    parser.add_argument("--mode", choices=MODES, default="train", help="train (prod release) or promote-beta (daily iOS TestFlight Everyone)")
    parser.add_argument("--platform", default="", help="admitted platform scope (ios, android, both; empty = self-gated both)")
    parser.add_argument(
        "--pin-ios",
        default="",
        help="optional audited iOS candidate (X.Y.Z/build, or none); fails closed on drift",
    )
    parser.add_argument(
        "--pin-android",
        default="",
        help="optional audited Android candidate (X.Y.Z/build, or none); fails closed on drift",
    )
    parser.add_argument(
        "--capture-health-override",
        default="",
        help="reason to advance rollouts past a health HOLD for this run only (empty = no override)",
    )
    parser.add_argument("--ios-replacement-reason", default="")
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
            mode=args.mode,
            platform=args.platform,
            pin_ios=args.pin_ios,
            pin_android=args.pin_android,
            capture_health_override=args.capture_health_override,
            ios_replacement_reason=args.ios_replacement_reason,
        )
    except DispatchError as error:
        print(f"dispatch failed: {error}", file=sys.stderr)
        return 1
    print(f"mobile-daily-train mode={args.mode} dry_run={args.dry_run} build={build_id}")
    print(f"https://codemagic.io/app/{args.app_id}/build/{build_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
