#!/usr/bin/env python3
"""Report production Grafana rule visibility using GET requests only."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, OpenerDirector, Request, build_opener

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.verify_pusher_live_alert_route import (  # noqa: E402
    ALERT_RULE_LIST_PATH,
    BATCH_PAGER_UIDS,
    BATCH_RUNTIME_PATH,
    FLEET_LIST_SIZE_LIMIT,
    SINGLE_RULE_SIZE_LIMIT,
    AlertRouteError,
    _token,
    index_live_rules,
    load_all_committed_rules,
)

GRAFANA_URL = "https://monitor.omi.me"
ORG_ID = 1
FOLDER_UID = "betdycdziadc0e"


class NoRedirect(HTTPRedirectHandler):
    def http_error_302(self, req, fp, code, msg, headers):
        # Let urllib raise HTTPError with the original status.
        return None

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302


def get_json(opener: OpenerDirector, token: str, path: str, size_limit: int) -> tuple[int | None, object]:
    request = Request(
        GRAFANA_URL + path, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"}, method="GET"
    )
    try:
        with opener.open(request, timeout=15) as response:
            status = response.status
            body = response.read(size_limit + 1)
    except HTTPError as exc:
        exc.close()
        return exc.code, None
    except (URLError, OSError):
        return None, None
    if len(body) > size_limit:
        return status, None
    try:
        return status, json.loads(body)
    except (UnicodeError, ValueError):
        return status, None


def runtime_uids(payload: object) -> set[str] | None:
    data = payload.get("data") if isinstance(payload, dict) and payload.get("status") == "success" else None
    groups = data.get("groups") if isinstance(data, dict) else None
    if not isinstance(groups, list):
        return None
    uids: set[str] = set()
    for group in groups:
        rules = group.get("rules") if isinstance(group, dict) else None
        if not isinstance(rules, list) or any(not isinstance(rule, dict) for rule in rules):
            return None
        uids.update(rule["uid"] for rule in rules if isinstance(rule.get("uid"), str))
    return uids


def collect(token: str, control_uid: str) -> dict:
    committed = load_all_committed_rules()
    groups = sorted({committed[uid]["ruleGroup"] for uid in BATCH_PAGER_UIDS})
    filtered_path = f"{BATCH_RUNTIME_PATH}?{urlencode({'rule_group': groups}, doseq=True)}"
    opener = build_opener(NoRedirect())

    org_status, org = get_json(opener, token, "/api/org", SINGLE_RULE_SIZE_LIMIT)
    list_status, payload = get_json(opener, token, ALERT_RULE_LIST_PATH, FLEET_LIST_SIZE_LIMIT)
    try:
        listed = index_live_rules(payload, path=ALERT_RULE_LIST_PATH) if list_status == 200 else None
    except AlertRouteError:
        listed = None

    filtered_status, filtered = get_json(opener, token, filtered_path, FLEET_LIST_SIZE_LIMIT)
    unfiltered_status, unfiltered = get_json(opener, token, BATCH_RUNTIME_PATH, FLEET_LIST_SIZE_LIMIT)
    filtered_uids = runtime_uids(filtered) if filtered_status == 200 else None
    unfiltered_uids = runtime_uids(unfiltered) if unfiltered_status == 200 else None

    rules = []
    for uid in (*BATCH_PAGER_UIDS, control_uid):
        status, rule = get_json(opener, token, f"{ALERT_RULE_LIST_PATH}/{uid}", SINGLE_RULE_SIZE_LIMIT)
        exact = rule.get("uid") == uid if status == 200 and isinstance(rule, dict) else None
        in_folder = rule.get("orgID") == ORG_ID and rule.get("folderUID") == FOLDER_UID if exact else None
        rules.append(
            {
                "uid": uid,
                "control": uid == control_uid,
                "listed": uid in listed if listed is not None else None,
                "direct_http": status,
                "direct_exact_uid": exact,
                "direct_matches_org_and_folder": in_folder,
                "runtime_filtered": uid in filtered_uids if filtered_uids is not None else None,
                "runtime_unfiltered": uid in unfiltered_uids if unfiltered_uids is not None else None,
            }
        )
    return {
        "observed_at": datetime.now(timezone.utc).isoformat(),
        "source_sha": os.environ.get("GITHUB_SHA"),
        "org_http": org_status,
        "current_org_matches": org.get("id") == ORG_ID if org_status == 200 and isinstance(org, dict) else None,
        "list_http": list_status,
        "list_count": len(listed) if listed is not None else None,
        "runtime_filtered_http": filtered_status,
        "runtime_unfiltered_http": unfiltered_status,
        "rules": rules,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--token-file", required=True, type=Path)
    parser.add_argument("--control-uid", required=True)
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", args.control_uid) or args.control_uid in BATCH_PAGER_UIDS:
        parser.error("supply a different Grafana rule UID for the positive control")
    try:
        token = _token(args.token_file)
    except (OSError, UnicodeError, AlertRouteError):
        parser.error("could not read a non-empty private token file")
    print(json.dumps(collect(token, args.control_uid), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
