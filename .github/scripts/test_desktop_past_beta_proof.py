from __future__ import annotations

import importlib.util
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

PATH = Path(__file__).with_name("desktop_past_beta_proof.py")
SPEC = importlib.util.spec_from_file_location("desktop_past_beta_proof", PATH)
assert SPEC and SPEC.loader
PROOF = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PROOF)

TAG = "v0.12.602+12602-macos"
POINTER = "desktop_update_channels/macos-beta"
ADMITTED = "2026-12-26T10:59:45.019888123Z"
SEEN = datetime(2026, 12, 26, 11, 0, tzinfo=timezone.utc)
LATER = SEEN + PROOF.MIN_AGE


def _release(tag: str) -> dict:
    build = tag.partition("+")[2].partition("-")[0]
    return {"fields": {"release_id": {"stringValue": tag}, "build_number": {"integerValue": build}}}


def _audit(created_at: str | None, broken: str = "v0.12.157+12157-macos") -> dict:
    fields = {"operation": {"stringValue": "rollout"}, "current_release_id": {"stringValue": broken}}
    if created_at is not None:
        fields["created_at"] = {"stringValue": created_at}
    return {"fields": fields}


class Database:
    def __init__(self) -> None:
        self.manifest: dict = {**_release(TAG), "createTime": ADMITTED}
        self.past = _release(TAG)
        self.current = _release("v0.12.605+12605-macos")
        self.audit_pages = [[_audit("2026-08-11T16:48:05.478679Z")]]
        self.read_times: list[str] = []
        self.fails_on = ""

    def __call__(self, path: str, query: dict[str, str]) -> dict:
        if self.fails_on and self.fails_on in path + str(query):
            raise OSError("HTTP Error 403: Forbidden")
        if path == "desktop_release_manifests/v0.12.602%2B12602-macos":
            return self.manifest
        if path == PROOF.AUDITS:
            page = int(query.get("pageToken", "0"))
            more = {"nextPageToken": str(page + 1)} if page + 1 < len(self.audit_pages) else {}
            return {"documents": self.audit_pages[page], **more}
        if path == POINTER and "readTime" in query:
            self.read_times.append(query["readTime"])
            return self.past
        if path == POINTER:
            return self.current
        raise AssertionError(path)


class PastBetaProofTests(unittest.TestCase):
    def setUp(self) -> None:
        self.database = Database()

    def _refuses(self, reason: str, now: datetime = LATER) -> None:
        with self.assertRaisesRegex(PROOF.NotProven, reason):
            PROOF.prove(TAG, fetch=self.database, now=now)

    def test_a_day_old_beta_that_a_newer_one_replaced_is_accepted(self) -> None:
        self.assertEqual(PROOF.prove(TAG, fetch=self.database, now=LATER), SEEN)
        self.assertEqual(self.database.read_times, ["2026-12-26T11:00:00Z"], "whole minutes only")

    def test_a_younger_beta_is_refused(self) -> None:
        self._refuses("less than 24 hours", LATER - timedelta(seconds=1))

    def test_a_release_that_was_registered_but_never_the_beta_is_refused(self) -> None:
        self.database.past = _release("v0.12.601+12601-macos")
        self._refuses("was not the Beta")
        self.database.past = {}
        self._refuses("was not the Beta")

    def test_a_missing_or_undated_manifest_is_refused(self) -> None:
        self.database.manifest = _release(TAG)
        self._refuses("no readable time")
        self.database.manifest = {}
        self._refuses("no Beta manifest")

    def test_any_rollback_since_then_is_refused_on_every_page(self) -> None:
        self.database.audit_pages.append([_audit("2026-12-26T18:00:00Z")])
        self._refuses("rollback or emergency Beta")

    def test_an_emergency_that_named_this_release_or_has_no_time_is_refused(self) -> None:
        self.database.audit_pages = [[_audit("2026-12-26T10:00:00Z", broken=TAG)]]
        self._refuses("rollback or emergency Beta")
        self.database.audit_pages = [[_audit(None)]]
        self._refuses("no readable time")

    def test_an_older_or_unreadable_current_beta_is_refused(self) -> None:
        self.database.current = _release("v0.12.601+12601-macos")
        self._refuses("older build")
        self.database.current = {}
        self._refuses("no build number")

    def test_a_failed_read_never_counts_as_proof(self) -> None:
        for part in ("desktop_release_manifests", "readTime", PROOF.AUDITS, POINTER):
            self.database.fails_on = part
            with self.assertRaises(OSError):
                PROOF.prove(TAG, fetch=self.database, now=LATER)


if __name__ == "__main__":
    unittest.main()
