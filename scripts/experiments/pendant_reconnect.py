#!/usr/bin/env python3
"""Offline EXP-005 readout. Input is PostHog JSON Lines, one event per line."""

import argparse
import json
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from math import hypot, sqrt
from zoneinfo import ZoneInfo

ELIGIBLE = "Pendant Reconnect Nudge Eligible"
SHOWN = "Pendant Reconnect Nudge Shown"
HEALTH = "Mobile Device Health Daily"
MODELS = {"Omi CV 1", "Friend Pendant"}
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
    health = defaultdict(list)
    cancellations = defaultdict(list)
    shown = defaultdict(dict)
    for row in rows:
        event = row["event"]
        if event not in (ELIGIBLE, SHOWN, HEALTH, CANCEL):
            continue
        props = row["properties"]
        if event == CANCEL:
            if props.get("billing_source") != "stripe_webhook_authoritative_owner":
                continue
        elif props.get("client_app_profile") != "production":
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
                roster[uid] = (at, arm, ZoneInfo(props["$timezone"]))
        elif event == SHOWN:
            shown[uid][props["event_id"]] = at
        elif event == HEALTH:
            day = date.fromisoformat(props["day"])
            eligible = props.get("device_model") in MODELS
            seconds = props.get("connected_seconds")
            health[uid].append((day, eligible, eligible and seconds is not None and seconds > 0))
        else:
            cancellations[uid].append(at)

    report = {"as_of": as_of.isoformat(), "unique_enrolled": len(roster)}
    reconnect = {arm: [] for arm in ARMS}
    cancel = {arm: [] for arm in ARMS}
    missing = {arm: 0 for arm in ARMS}
    missing_pendant = {arm: 0 for arm in ARMS}
    repeat = []
    for uid, (start, arm, zone) in roster.items():
        local = start.astimezone(zone)
        # Day 7 closes at midnight on day 8. Allow seven more local days for backfill.
        midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
        if midnight + timedelta(days=15) <= as_of:
            days = [(eligible, linked) for day, eligible, linked in health[uid] if 1 <= (day - local.date()).days <= 7]
            missing[arm] += not days
            missing_pendant[arm] += not any(eligible for eligible, _ in days)
            reconnect[arm].append(any(linked for _, linked in days))
        if start + MONTH <= as_of:
            cancel[arm].append(any(start < t <= start + MONTH for t in cancellations[uid]))
            if arm == "treatment":
                repeat.append(sum(start <= t < start + MONTH for t in shown[uid].values()) > 1)
    report["reconnected_7_local_days"] = compare(reconnect)
    report["no_health_row"] = missing
    report["no_eligible_pendant_row"] = missing_pendant
    report["stripe_cancellation_scheduled_30d"] = compare(cancel)
    report["repeat_shown_30d_treatment"] = wilson(sum(repeat), len(repeat))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=argparse.FileType("r", encoding="utf-8"))
    parser.add_argument("--as-of", type=instant, required=True, help="complete-through time with timezone")
    args = parser.parse_args()
    print(json.dumps(readout(map(json.loads, args.export), args.as_of), indent=2))
