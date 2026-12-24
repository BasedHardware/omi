#!/usr/bin/env python3
"""Offline EXP-005 readout. Input is PostHog JSON Lines, one event per line."""

import argparse
import json
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from math import hypot, sqrt

ELIGIBLE = "Pendant Reconnect Nudge Eligible"
SHOWN = "Pendant Reconnect Nudge Shown"
CONNECTED = "Device Connected"
CANCEL = "Billing Subscription Cancellation Scheduled"
ARMS = ("treatment", "holdout")
MONTH = timedelta(days=30)


def instant(value):
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise ValueError("timezone required")
    return stamp.astimezone(timezone.utc)


def wilson(count, total):
    if not total:
        return {"n": 0, "events": 0, "rate": None, "ci95": None}
    z = 1.959963984540054
    p = count / total
    scale = 1 + z**2 / total
    center = (p + z**2 / (2 * total)) / scale
    half = z * sqrt((p * (1 - p) + z**2 / (4 * total)) / total) / scale
    return {"n": total, "events": count, "rate": p, "ci95": [max(0, center - half), min(1, center + half)]}


def compare(samples):
    result = {arm: wilson(sum(samples[arm]), len(samples[arm])) for arm in ARMS}
    a, b = (result[arm] for arm in ARMS)
    diff = bounds = None
    if a["n"] and b["n"]:
        p, q = a["rate"], b["rate"]
        diff = 100 * (p - q)
        # Newcombe's independent-proportions interval using Wilson limits.
        bounds = [
            diff - 100 * hypot(p - a["ci95"][0], b["ci95"][1] - q),
            diff + 100 * hypot(a["ci95"][1] - p, q - b["ci95"][0]),
        ]
    return dict(result, difference_pp=diff, ci95_pp=bounds)


def readout(rows, as_of):
    roster = {}
    times = defaultdict(lambda: defaultdict(list))
    shown = defaultdict(dict)
    for row in rows:
        event = row["event"]
        if event not in (ELIGIBLE, SHOWN, CONNECTED, CANCEL):
            continue
        props = row["properties"]
        if event == CANCEL:
            if props.get("billing_source") != "stripe_webhook_authoritative_owner":
                continue
        elif props.get("client_app_profile") != "production":
            continue
        if event == CONNECTED and (props.get("type"), props.get("hardware_family")) not in {
            ("omi", "omi_cv1"),
            ("friendPendant", "friend_pendant"),
        }:
            continue
        uid = row["distinct_id"]
        if not isinstance(uid, str) or not uid.strip():
            raise ValueError("missing account identity")
        at = instant(props["occurred_at"])
        if at > as_of:
            continue
        if props.get("omi_sample_pct") not in (None, 100, "100"):
            raise ValueError("sampled rows cannot establish person-level incidence")
        if event == ELIGIBLE:
            arm = props["arm"]
            if arm not in ARMS or (uid in roster and roster[uid][1] != arm):
                raise ValueError("unknown or conflicting assignment")
            if uid not in roster or at < roster[uid][0]:
                roster[uid] = (at, arm)
        elif event == SHOWN:
            shown[uid][props["event_id"]] = at
        else:
            times[uid][event].append(at)

    report = {"as_of": as_of.isoformat(), "unique_enrolled": len(roster)}
    for event, window, name in (
        (CONNECTED, timedelta(hours=168), "reconnected_168h"),
        (CANCEL, MONTH, "stripe_cancellation_scheduled_30d"),
    ):
        samples = {arm: [] for arm in ARMS}
        for uid, (start, arm) in roster.items():
            end = start + window
            if end <= as_of:
                samples[arm].append(any(start < t <= end for t in times[uid][event]))
        report[name] = compare(samples)
    mature = [
        sum(start <= t < start + MONTH for t in shown[uid].values())
        for uid, (start, arm) in roster.items()
        if arm == "treatment" and start + MONTH <= as_of
    ]
    report["repeat_shown_30d_treatment"] = wilson(sum(n > 1 for n in mature), len(mature))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=argparse.FileType("r", encoding="utf-8"))
    parser.add_argument("--as-of", type=instant, required=True, help="complete-through time with timezone")
    args = parser.parse_args()
    print(json.dumps(readout(map(json.loads, args.export), args.as_of), indent=2))
