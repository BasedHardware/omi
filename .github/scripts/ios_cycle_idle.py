"""Prove a scheduled iOS poll has no work before reserving a Codemagic machine."""

from __future__ import annotations

import json
import os
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "app" / "scripts"))

import mobile_daily_train as train  # noqa: E402


def _sampling_get(method: str, url: str, body=None) -> dict:
    # Use the train's exact reconciliation logic. Any proposed write needs the full train.
    if method != "GET" or body is not None:
        raise train.release_health.ReleaseHealthError("sampling reconciliation required")
    request = urllib.request.Request(url)
    request.add_unredirected_header("Authorization", "Bearer " + os.environ["POSTHOG_PERSONAL_API_KEY"])
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.load(response)


def idle(*, now: datetime | None = None) -> bool:
    asc = train._asc_rest_json
    pending = train.ios_versions_in_state(asc, train.PENDING_STATE)
    if len(pending) != 1 or pending[0].state != train.PENDING_STATE:
        return False
    live = train.ios_versions_in_state(asc, train.LIVE_STATE)
    newest = train.newest_version(row.version for row in live)
    live = [row for row in live if row.version == newest]
    if not newest or len(live) != 1 or live[0].state != train.LIVE_STATE:
        return False
    phase = train.ios_phased_release(live[0].id)
    if not phase or phase["attributes"]["phasedReleaseState"] != "COMPLETE":
        return False
    build = train.ios_version_build(pending[0].id)
    if not build:
        return False
    group = train.ios_external_beta_group(asc, train.IOS_PUBLIC_BETA_GROUP)
    _, installable, _, uploaded = train.ios_beta_readback(asc, build["id"], group)
    start = train._asc_timestamp(uploaded)
    if not installable or start is None:
        return False
    # The actual soak starts at upload or later. Leave the last polling interval
    # to the full train so queue time can overlap the end of the soak.
    age = (now or datetime.now(timezone.utc)) - start
    if not timedelta(0) <= age < timedelta(hours=train.IOS_BETA_MIN_SOAK_HOURS, minutes=-30):
        return False
    number = str(build["attributes"]["version"])
    if train.ios_review_sampling_builds(asc) != [number]:
        return False
    beta = train.ios_beta_group_sampling_builds(asc, group)
    if number not in beta:
        return False
    # The approved build is the only iOS canary; beta group builds never get one (SCA-3665).
    ok, _ = train.release_health.sync_posthog_canary_builds([number], platform="ios", http_request=_sampling_get)
    return ok


if __name__ == "__main__":
    try:
        if idle():
            print("Approved iOS build is still soaking. Live phase complete, beta and sampling verified.")
            with open(os.environ["GITHUB_OUTPUT"], "a") as output:
                print("idle=true", file=output)
    except Exception as exc:
        print(f"Could not prove the iOS poll is idle ({type(exc).__name__}). Running the full train.")
