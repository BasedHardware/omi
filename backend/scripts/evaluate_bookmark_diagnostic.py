"""Score a settled staging bookmark diagnostic receipt. No production access."""

import argparse
import json
import math


def count(value):
    if type(value) is not int or value < 0:
        raise ValueError("expected a nonnegative integer count")
    return value


def milliseconds(value):
    if type(value) not in (float, int) or not math.isfinite(value) or value < 0:
        raise ValueError("expected finite, nonnegative milliseconds")
    return value


def evaluate(receipt, required_routes):
    stops, missing = [], []
    native = count(receipt["native_exit"])
    if native == 1:
        stops.append("native guard trip")
    elif native != 0:
        missing.append("native guard did not pass")

    reserved = count(receipt["reserved_reads"])
    observed = count(receipt["observed_extra_reads"])
    max_pair = count(receipt["max_pair_reserved_reads"])
    if observed > reserved or reserved >= 100_000 or max_pair > 500:
        stops.append("read budget exhausted or violated")
    if max_pair == 0 or receipt["budget_verified"] is not True:
        missing.append("read budget enforcement unverified")
    if receipt["inverse_verified"] is not True:
        missing.append("inverse unverified")

    for route in required_routes:
        row = receipt["routes"].get(route)
        if row is None:
            missing.append(f"{route}: missing route evidence")
            continue
        if count(row["divergences"]) or count(row["compare_errors"]):
            stops.append(f"{route}: parity divergence or error")
        cases = {"offset_300_limit_20", "dated", "tied_sort", "hidden_boundary"}
        if count(row["whole_page_matches"]) < 100 or not cases.issubset(row["cases"]):
            missing.append(f"{route}: whole-page parity coverage")
        for stage, limit in (("lookup", 50), ("record", 100)):
            sample = row[stage]
            p95 = milliseconds(sample["p95_ms"])
            if count(sample["invocations"]) < 100:
                missing.append(f"{route}: {stage} sample floor")
            elif p95 > limit:
                stops.append(f"{route}: {stage} p95 exceeds {limit} ms")
        for cohort in ("offset_zero", "positive_offset"):
            sample = row[cohort]
            candidate = milliseconds(sample["candidate_p95_ms"])
            incumbent = milliseconds(sample["incumbent_p95_ms"])
            if min(count(sample["candidate_n"]), count(sample["incumbent_n"])) < 100:
                missing.append(f"{route}: {cohort} sample floor")
            elif candidate > incumbent * 1.25 and candidate > incumbent + 250:
                stops.append(f"{route}: {cohort} p95 regression")

    verdict = "STOP" if stops else "INSUFFICIENT_DATA" if missing else "PASS"
    return {"verdict": verdict, "stops": stops, "missing": missing}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipt", type=argparse.FileType("r"))
    parser.add_argument("--route", action="append", required=True)
    args = parser.parse_args()
    try:
        result = evaluate(json.load(args.receipt), args.route)
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        result = {"verdict": "INSUFFICIENT_DATA", "error": str(exc)}
    print(json.dumps(result))
    return {"PASS": 0, "STOP": 1, "INSUFFICIENT_DATA": 4}[result["verdict"]]


if __name__ == "__main__":
    raise SystemExit(main())
