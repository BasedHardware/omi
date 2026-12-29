"""Match bounded, content-free builder receipts to a card at the collector's fixed read time."""

import hashlib
import json
from collections import defaultdict

from dashboard_views import view_sql

STAGES = {
    "creation": "Last speech to document creation",
    "saved": "Last speech to sufficient saved words",
    "after_saved": "Additional wait for document after words",
    "listed": "Last speech to first observed finished publication",
    "saved_request": "Saved words to publishing task request (ordered only)",
    "request_due": "Publishing task request to original due time",
    "due_pass": "Due time to publishing pass (includes redeliveries and earlier passes)",
    "pass_create": "Writing pass start to document creation",
    "pass_publish": "Publishing pass start to observed finished card",
}
COUNTS = {
    "already_created": "No additional wait for document after speech and words",
    "publish": "Observed finished-card publication",
    "defer": "Observed explicit preview deferral",
    "retry": "Observed transaction retry for this card",
    "redelivery": "Publishing task had an earlier delivery",
    "no_decision": "No attributable builder decision",
}


def tag(*parts):
    return hashlib.sha256(json.dumps(parts, separators=(",", ":")).encode()).hexdigest()[:32]


def read_receipts(path, snapshot):
    index = defaultdict(set)
    if path:
        with path.open() as stream:
            for line in stream:
                _, marker, payload = line.partition("event=v3_card_pass ")
                if not marker:
                    continue
                fields = dict(pair.split("=", 1) for pair in payload.split())
                if int(fields["seen_ms"]) <= snapshot * 1000:
                    receipt = tuple(sorted(fields.items()))
                    index[("card", fields["card"])].add(receipt)
                    if fields["claims"] != "-":
                        index[("claims", fields["claims"])].add(receipt)
    return index


def match(receipts, conv, created, saved):
    """Never infer ownership from an owner wake, a shared recording, or a nearby pass."""
    if not receipts or created is None:
        return {}, {"no_decision"}
    target = tag(conv.account, conv.conversation_id)
    window = tag(round(conv.started_at * 1000), round(conv.finished_at * 1000), sorted(set(conv.recordings)))
    rows = [dict(r) for r in receipts.get(("card", target), ()) if dict(r)["window"] == window]
    # The first exact-id, exact-window finished write seen after creation is an upper bound.
    # A pre-existing open id can have a different birth window after refinement.
    published = [r for r in rows if r["listed"] == "1" and int(r["seen_ms"]) + 1 >= created * 1000]
    first = min(published, key=lambda r: int(r["seen_ms"]), default=None)
    births = [r for r in rows if r["birth"] == "1" and int(r["pass_ms"]) - 1 <= created * 1000 <= int(r["seen_ms"]) + 1]
    birth = births[0] if len(births) == 1 else None
    times, decisions = {}, set()
    if birth:
        times["pass_create"] = max(0, created - int(birth["pass_ms"]) / 1000)
    if first:
        finished_at = created if first == birth else int(first["seen_ms"]) / 1000
        times["listed"] = max(0, finished_at - conv.finished_at)
        times["pass_publish"] = max(0, finished_at - int(first["pass_ms"]) / 1000)
        decisions.add("publish")
    anchor = first or birth
    if anchor and anchor["claims"] != "-":
        # Only identical owner-scoped source intervals link an earlier attempt, even if an old
        # card had another id. Sharing a long recording or a fraction of a claim is insufficient.
        related = (dict(r) for r in receipts.get(("claims", anchor["claims"]), ()))
        for earlier in related:
            if int(earlier["seen_ms"]) <= int(anchor["seen_ms"]) and earlier["decision"] in ("defer", "retry"):
                decisions.add(earlier["decision"])
    if not decisions:
        decisions.add("no_decision")
    if not first:
        return times, decisions
    if int(first["delivery_retry"]) > 0:
        decisions.add("redelivery")
    request, due, start = (int(first[k]) / 1000 for k in ("request_ms", "due_ms", "pass_ms"))
    if request > 0 and due > 0:
        # Immediate Cloud Tasks wakes use seconds and can be due just before the call.
        due = max(request, due)
        if request <= start:
            times["request_due"] = due - request
        if due <= start:
            times["due_pass"] = start - due
        if saved is not None and saved <= request:
            times["saved_request"] = request - saved
    return times, decisions


def weekly_view(latency):
    week = latency["periods"]["last7d"]
    counts = week["checkpoints"]
    n = counts["n"]
    rows = []
    for key, label in STAGES.items():
        cell = week["card_trace"].get(key, {})
        rows.append([label, n, cell.get("observed", 0), cell.get("p90"), latency["cutoff"]])
    for key, label in COUNTS.items():
        count = counts.get("card_" + key, 0)
        rows.append([label, n, count, None, latency["cutoff"]])
    return view_sql(
        ["position", "stage", "eligible", "observed", "p90_seconds", "cutoff_epoch"],
        [[i, *row] for i, row in enumerate(rows)],
    )
