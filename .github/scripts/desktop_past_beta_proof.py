#!/usr/bin/env python3
"""Print the generation the macOS Beta pointer had when it named a release, or refuse.

Stable promotion takes the current Beta. A newer Beta can replace it within hours, so the caller may
name an earlier one. The database keeps the pointer's own history: this reads the pointer as it was just
after the release's manifest was written, which happens in the transaction that makes it the Beta. The
server then checks this generation inside the write that changes Stable, together with the release's age
and everything that happened to Beta since. Anything missing, unreadable, or past the kept history refuses.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from typing import Any, Callable

Fetch = Callable[[str, dict[str, str]], dict[str, Any]]


class NotProven(ValueError):
    """The release cannot be shown to have been the Beta."""


def _values(document: dict[str, Any], release_tag: str, what: str) -> dict[str, Any]:
    """The document's fields, if it names exactly this release and its build."""
    fields = document.get("fields")
    build = release_tag.partition("+")[2].partition("-")[0]
    if (
        not isinstance(fields, dict)
        or fields.get("release_id") != {"stringValue": release_tag}
        or fields.get("build_number") != {"integerValue": build}
    ):
        raise NotProven(f"{what} does not name {release_tag}")
    return fields


def beta_generation(release_tag: str, *, fetch: Fetch) -> int:
    manifest = fetch(f"desktop_release_manifests/{urllib.parse.quote(release_tag, safe='')}", {})
    _values(manifest, release_tag, "the manifest")
    written = re.fullmatch(r"(\d{4}-\d\d-\d\dT\d\d:\d\d):\d\d(?:\.\d+)?Z", str(manifest.get("createTime")))
    if written is None:
        raise NotProven("the manifest has no readable time")
    # Reads of the past take whole minutes, so this is the first one after the Beta changed.
    seen = datetime.strptime(written[1], "%Y-%m-%dT%H:%M") + timedelta(minutes=1)
    past = fetch("desktop_update_channels/macos-beta", {"readTime": f"{seen:%Y-%m-%dT%H:%M}:00Z"})
    generation = _values(past, release_tag, f"Beta at {seen:%Y-%m-%d %H:%M}Z").get("generation")
    value = generation.get("integerValue") if isinstance(generation, dict) else None
    if not isinstance(value, str) or not re.fullmatch(r"[1-9][0-9]*", value):
        raise NotProven("the Beta pointer of that time has no generation")
    return int(value)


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
    try:
        print(beta_generation(args.release_tag, fetch=_firestore(args.project, args.database, os.environ["ACCESS_TOKEN"])))
    except (NotProven, OSError, ValueError) as exc:
        raise SystemExit(f"Stable promotion refused: {exc}") from exc
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
