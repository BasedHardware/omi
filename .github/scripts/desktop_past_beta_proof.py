#!/usr/bin/env python3
"""Prove that a release was the macOS Beta at least a day ago and that no Beta was rolled back since.

Stable promotion takes the current Beta. A newer Beta can replace it within hours, so a named
earlier one is accepted when the production database proves all of this:

- its manifest, written in the transaction that made it the Beta, is at least MIN_AGE old;
- the Beta pointer of that time, read back from the database's own history, names it;
- no rollback or emergency Beta was recorded since then, and Beta serves no older build now.

Anything missing, unreadable, or past the history the database keeps refuses the promotion.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

MIN_AGE = timedelta(hours=24)
AUDITS = "desktop_beta_breakglass_audits"
Fetch = Callable[[str, dict[str, str]], dict[str, Any]]


class NotProven(ValueError):
    """The release cannot be shown to qualify."""


def _time(value: object, what: str) -> datetime:
    # Firestore writes up to nine decimals; Python reads six.
    text = re.sub(r"(\.\d{6})\d+", r"\1", value) if isinstance(value, str) else ""
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        parsed = None
    if parsed is None or parsed.tzinfo is None:
        raise NotProven(f"{what} has no readable time")
    return parsed


def _field(document: dict[str, Any], name: str, kind: str) -> Any:
    return ((document.get("fields") or {}).get(name) or {}).get(kind)


def _build(document: dict[str, Any], what: str) -> int:
    value = _field(document, "build_number", "integerValue")
    if not isinstance(value, str) or not value.isdigit():
        raise NotProven(f"{what} has no build number")
    return int(value)


def _audits(fetch: Fetch) -> list[dict[str, Any]]:
    documents: list[dict[str, Any]] = []
    token = ""
    while True:
        page = fetch(AUDITS, {"pageSize": "300", **({"pageToken": token} if token else {})})
        documents += page.get("documents") or []
        token = page.get("nextPageToken") or ""
        if not token:
            return documents


def prove(release_tag: str, *, fetch: Fetch, now: datetime) -> datetime:
    """Return when the release was seen as the Beta, or raise NotProven."""
    manifest = fetch(f"desktop_release_manifests/{urllib.parse.quote(release_tag, safe='')}", {})
    if _field(manifest, "release_id", "stringValue") != release_tag:
        raise NotProven(f"{release_tag} has no Beta manifest")
    admitted = _time(manifest.get("createTime"), "the manifest")
    # Reads of the past take whole minutes, so this is the first one after the Beta changed.
    seen = admitted.replace(second=0, microsecond=0) + timedelta(minutes=1)
    if now - seen < MIN_AGE:
        raise NotProven(f"{release_tag} reached Beta less than {MIN_AGE.total_seconds() / 3600:.0f} hours ago")
    past = fetch("desktop_update_channels/macos-beta", {"readTime": seen.strftime("%Y-%m-%dT%H:%M:%SZ")})
    if _field(past, "release_id", "stringValue") != release_tag:
        raise NotProven(f"{release_tag} was not the Beta at {seen:%Y-%m-%d %H:%M}Z")
    for audit in _audits(fetch):
        recorded = _time(_field(audit, "created_at", "stringValue"), "a rollback record")
        if recorded >= admitted or _field(audit, "current_release_id", "stringValue") == release_tag:
            raise NotProven(f"a rollback or emergency Beta was recorded at {recorded:%Y-%m-%d %H:%M}Z")
    current = fetch("desktop_update_channels/macos-beta", {})
    if _build(current, "the current Beta") < _build(manifest, release_tag):
        raise NotProven("Beta serves an older build now")
    return seen


def _firestore(project: str, database: str, token: str) -> Fetch:
    base = f"https://firestore.googleapis.com/v1/projects/{project}/databases/{database}/documents/"

    def fetch(path: str, query: dict[str, str]) -> dict[str, Any]:
        url = base + path + (f"?{urllib.parse.urlencode(query)}" if query else "")
        request = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
        with urllib.request.urlopen(request, timeout=30) as response:
            document = json.load(response)
        if not isinstance(document, dict):
            raise NotProven("the database returned no document")
        return document

    return fetch


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project", required=True)
    parser.add_argument("--database", required=True)
    parser.add_argument("--release-tag", required=True)
    args = parser.parse_args()
    fetch = _firestore(args.project, args.database, os.environ["ACCESS_TOKEN"])
    try:
        seen = prove(args.release_tag, fetch=fetch, now=datetime.now(timezone.utc))
    except (NotProven, OSError, ValueError) as exc:
        raise SystemExit(f"Stable promotion refused: {exc}") from exc
    print(f"{args.release_tag} was the Beta at {seen:%Y-%m-%d %H:%M}Z, and no Beta was rolled back since.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
