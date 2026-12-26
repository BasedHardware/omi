"""Distribute only the audited build currently attached to the iOS release train."""

import json
import urllib.error
import urllib.parse
import urllib.request

EVERYONE = "d0658c38-19f0-441b-921f-04951ee25427"
APPROVED = {"BETA_APPROVED", "READY_FOR_BETA_TESTING", "IN_BETA_TESTING"}


class CanaryError(Exception):
    pass


def asc_request(token, path, method="GET", data=None):
    body = json.dumps(data).encode() if data is not None else None
    request = urllib.request.Request(
        f"https://api.appstoreconnect.apple.com/v1/{path}",
        data=body, method=method,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            raw = response.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raise CanaryError(f"{method} {path.split('?')[0]} returned HTTP {exc.code}") from exc
    except (OSError, ValueError) as exc:
        raise CanaryError(f"{method} {path.split('?')[0]} failed ({type(exc).__name__})") from exc


def versions(request, app, **filters):
    query = {f"filter[{key}]": value for key, value in filters.items()}
    query.update({"filter[platform]": "IOS", "include": "build", "limit": 200})
    result = request(f"apps/{app}/appStoreVersions?{urllib.parse.urlencode(query)}")
    if result.get("links", {}).get("next"):
        raise CanaryError("App Store versions read exceeded one page")
    versions = result["data"]
    builds = {row["id"]: row for row in result.get("included", []) if row["type"] == "builds"}
    for version in versions:
        link = version["relationships"]["build"]["data"]
        yield version, builds[link["id"]] if link else None


def build_beta(request, build_id):
    # Reading through the build supports both beta detail and exact group IDs.
    doc = request(f"builds/{build_id}?include=betaGroups,buildBetaDetail&limit%5BbetaGroups%5D=50")
    relationships = doc["data"]["relationships"]
    membership = relationships["betaGroups"]
    groups = {row["id"] for row in membership["data"]}
    if EVERYONE not in groups and membership.get("links", {}).get("next"):
        raise CanaryError("build beta groups read exceeded one page")
    detail_id = relationships["buildBetaDetail"]["data"]["id"]
    detail = next(
        (row["attributes"] for row in doc.get("included", [])
         if row["type"] == "buildBetaDetails" and row["id"] == detail_id),
        None,
    )
    if detail is None:
        raise CanaryError("build beta detail was missing")
    return EVERYONE in groups, detail["externalBuildState"]


def relationship(kind, resource_id):
    return {"data": {"type": kind, "id": resource_id}}


def reconcile(request, current_build):
    """Re-read the exact store attachment before review submission or group assignment."""
    selected = current_build()
    if selected is None:
        return "superseded-or-unsubmitted", None, None
    build_id = selected["id"]
    member, state = build_beta(request, build_id)
    if member and state == "IN_BETA_TESTING":
        return "available", member, state
    if state not in APPROVED | {"READY_FOR_BETA_SUBMISSION"}:
        return "waiting" if state in {"WAITING_FOR_BETA_REVIEW", "IN_BETA_REVIEW"} else "unavailable", member, state

    if state in APPROVED and not member:
        group = request(f"betaGroups/{EVERYONE}")["data"]["attributes"]
        if group["name"] != "Everyone" or group["isInternalGroup"] is not False:
            raise CanaryError("configured Everyone group is not the expected external group")

    # A new build attachment, release brake, or regression can invalidate the
    # pin while Apple is approving the beta or while readback is in progress.
    latest = current_build()
    if latest is None or latest["id"] != build_id:
        return "superseded-or-held", member, state

    error = None
    try:
        if state == "READY_FOR_BETA_SUBMISSION":
            request("betaAppReviewSubmissions", "POST", {
                "data": {"type": "betaAppReviewSubmissions",
                         "relationships": {"build": relationship("builds", build_id)}},
            })
        elif not member:
            request(f"betaGroups/{EVERYONE}/relationships/builds", "POST",
                    {"data": [relationship("builds", build_id)["data"]]})
    except CanaryError as exc:
        # The POST may have committed despite a lost response or a conflicting retry.
        error = exc

    member, readback_state = build_beta(request, build_id)
    if member and readback_state == "IN_BETA_TESTING":
        return "available", member, readback_state
    if error is not None and readback_state == state and not member:
        raise error
    return "waiting", member, readback_state
