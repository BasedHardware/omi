"""Every Beta move leaves a record, and Stable takes an earlier Beta only when those records prove it.

The history comes from the real admission, rollback and emergency functions. The same rule runs against
Google's Firestore emulator in testing/desktop_beta_admission/firestore_contention_test.py.
"""

from datetime import datetime, timedelta, timezone

import pytest
from fakeredis import FakeRedis
from google.cloud.firestore import SERVER_TIMESTAMP

from database import redis_db
from database.desktop_beta_breakglass import emergency_rollout_beta, rollback_beta
from database.desktop_update_channels import (
    BETA_HISTORY_COLLECTION,
    CHANNELS_COLLECTION,
    MANIFESTS_COLLECTION,
    admit_qualified_beta_manifest,
    capture_beta_admission,
    manifest_digest,
    normalize_release_manifest,
    promote_channel,
    register_release_manifest,
    reserve_beta_candidate,
    set_beta_admission_enabled,
)
from tests.unit.fixtures.desktop_release_manifest import make_desktop_release_manifest
from tests.unit.fixtures.strict_firestore_transaction import (
    StrictFirestore,
    StrictFirestoreCollection,
    StrictFirestoreDocument,
    StrictFirestoreSnapshot,
)

ADMITTED = datetime(2026, 12, 26, 10, 59, 45, 19000, tzinfo=timezone.utc)
A_DAY_LATER = ADMITTED + timedelta(hours=24)
BETA, STABLE = (CHANNELS_COLLECTION, "macos-beta"), (CHANNELS_COLLECTION, "macos-stable")


def _tag(build):
    return f"v0.12.{build - 12000}+{build}-macos"


def _manifest(build, **overrides):
    tag, version = _tag(build), f"0.12.{build - 12000}"
    asset = f"https://github.com/BasedHardware/omi/releases/download/{tag}"
    base = make_desktop_release_manifest()
    contract = {**base["compatibility_contract"], "app_release_id": tag, "app_version": version}
    values = {
        "release_id": tag,
        "version": version,
        "build_number": build,
        "zip_url": f"{asset}/Omi.zip",
        "dmg_url": f"{asset}/omi.dmg",
        "qualification_evidence_asset": f"qualification-evidence-{tag}.json",
        "compatibility_contract": {**contract, "app_build_number": build},
        **overrides,
    }
    return normalize_release_manifest(make_desktop_release_manifest(**values))


class _Collection(StrictFirestoreCollection):
    def document(self, name):
        return _Document(self._database, (*self._path, name))

    def where(self, *, filter):
        return _Query(self._database, self._path, filter)


class _Query:
    """One collection filtered by one field, read in a transaction."""

    def __init__(self, database, path, field_filter):
        self._database, self._path, self._filter = database, path, field_filter

    def stream(self, *, transaction):
        assert transaction._database is self._database
        transaction._assert_read_allowed()
        field, wanted = self._filter.field_path, self._filter.value
        matches = {"==": lambda value: value == wanted, ">=": lambda value: value >= wanted}[self._filter.op_string]
        for path, row in reversed(list(self._database.rows.items())):
            if path[:-1] == self._path and type(row.get(field)) is type(wanted) and matches(row[field]):
                snapshot = StrictFirestoreSnapshot(row)
                snapshot.id = path[-1]
                yield snapshot


class _Document(StrictFirestoreDocument):
    def get(self, transaction=None):
        snapshot = super().get(transaction)
        snapshot.read_time = self._database.now
        return snapshot


class _Database(StrictFirestore):
    """StrictFirestore with a clock of its own and the two queries of this check."""

    now = ADMITTED

    def collection(self, name):
        return _Collection(self, (name,))

    def _committed(self, result):
        for row in self.rows.values():
            if row.get("committed_at") is SERVER_TIMESTAMP:
                row["committed_at"] = self.now
        return result

    def admit(self, build):
        """Beta takes this build the ordinary way."""
        reserve_beta_candidate(_tag(build), firestore_client=self)
        set_beta_admission_enabled(True, firestore_client=self)
        control = capture_beta_admission(_tag(build), firestore_client=self)["control_generation"]
        return self._committed(
            admit_qualified_beta_manifest(_manifest(build), control_generation=control, firestore_client=self)
        )

    def incident(self, build, *, emergency=False):
        """An operator moves Beta back to a build, or forces an unqualified higher one."""
        current = self.rows[BETA]
        request = {
            "current_release_id": current["release_id"],
            "target_release_id": _tag(build),
            "expected_generation": current["generation"],
            "actor": "release-operator",
            "reason": "Beta crashes before startup",
            "incident_url": "https://github.com/BasedHardware/omi/issues/12345",
            "request_id": f"https://github.com/BasedHardware/omi/actions/runs/{current['generation']}/attempts/1",
            "normal_path_unavailable": "qualification runner is unavailable" if emergency else None,
        }
        if not emergency:
            return self._committed(rollback_beta(request, firestore_client=self))
        forced = _manifest(
            build,
            qualification_tier="emergency",
            qualification_passed=False,
            qualification_evidence_asset="desktop-smoke-result.json",
        )
        return self._committed(emergency_rollout_beta(request, forced, firestore_client=self))

    def history(self):
        return {int(path[1]): row for path, row in self.rows.items() if path[0] == BETA_HISTORY_COLLECTION}

    def promote(self, build, **kwargs):
        request = {"expected_generation": 8, "past_beta": True, **kwargs}
        return promote_channel("macos", "stable", _tag(build), firestore_client=self, **request)

    def refuses(self, build, reason, **kwargs):
        before = self.rows[STABLE]
        with pytest.raises(ValueError, match=reason):
            self.promote(build, **kwargs)
        assert self.rows[STABLE] == before


@pytest.fixture
def database(monkeypatch):
    cache = FakeRedis()
    monkeypatch.setattr(redis_db, "request_deadline_redis_client", lambda: cache)
    # Beta moved long before the records began: its first recorded generation is not its first one.
    result = _Database(
        {
            STABLE: {"release_id": _tag(12585), "build_number": 12585, "generation": 8},
            BETA: {"release_id": _tag(12150), "build_number": 12150, "generation": 22},
        }
    )
    result.admit(12156)
    result.incident(12157, emergency=True)
    result.admit(12601)
    return result


def test_every_beta_move_leaves_one_record_with_the_database_time(database):
    database.admit(12602)
    assert database.admit(12602)["idempotent"]
    database.now = later = ADMITTED + timedelta(minutes=7)
    database.incident(12601)
    database.admit(12602)

    records = database.history()
    assert [(number, row["operation"], row["release_id"]) for number, row in sorted(records.items())] == [
        (23, "admission", _tag(12156)),
        (24, "rollout", _tag(12157)),
        (25, "admission", _tag(12601)),
        (26, "admission", _tag(12602)),
        (27, "rollback", _tag(12601)),
        (28, "admission", _tag(12602)),
    ]
    assert database.rows[BETA]["generation"] == 28
    assert records[26] == {
        "schema_version": 1,
        "platform": "macos",
        "channel": "beta",
        "operation": "admission",
        "release_id": _tag(12602),
        "build_number": 12602,
        "generation": 26,
        "manifest_sha256": manifest_digest(_manifest(12602)),
        "committed_at": ADMITTED,
    }
    assert records[27]["committed_at"] == records[28]["committed_at"] == later


@pytest.mark.parametrize("newer", [(), (12603,), (12603, 12605)])
def test_a_day_old_beta_with_only_ordinary_newer_ones_becomes_stable(database, newer):
    for build in (12602, *newer):
        database.admit(build)
        database.now += timedelta(hours=3)
    database.now = A_DAY_LATER

    pointer = database.promote(12602)

    assert (pointer["release_id"], pointer["generation"]) == (_tag(12602), 9)
    assert database.rows[STABLE] == pointer
    assert database.promote(12602) == pointer


def test_the_day_starts_when_the_release_became_the_beta(database):
    database.now = ADMITTED - timedelta(days=3)
    register_release_manifest(_manifest(12602), firestore_client=database)
    database.now = ADMITTED
    database.admit(12602)
    database.admit(12603)
    for too_early in (ADMITTED, A_DAY_LATER - timedelta(microseconds=1)):
        database.now = too_early
        database.refuses(12602, "less than 24 hours")
    database.now = None
    database.refuses(12602, "gave no time")
    database.now = A_DAY_LATER
    database.promote(12602)


@pytest.mark.parametrize("back_to", [12601, 12602, 12603])
@pytest.mark.parametrize("afterwards", [(), (12605,), (12606, 12607)])
def test_a_rollback_since_then_refuses_for_good(database, back_to, afterwards):
    for build in (12602, 12603, 12605):
        database.admit(build)
    database.incident(back_to)
    for build in afterwards:
        database.admit(build)
    database.now = A_DAY_LATER

    database.refuses(12602, "rolled back or replaced")


def test_admitting_a_rolled_back_release_again_does_not_hide_the_rollback(database):
    database.admit(12602)
    database.incident(12601)
    database.admit(12602)
    database.admit(12603)
    database.now = A_DAY_LATER
    database.refuses(12602, "rolled back or replaced")
    # The newer one came after all of that.
    database.promote(12603)


def test_an_emergency_beta_since_then_refuses(database):
    database.admit(12602)
    database.incident(12604, emergency=True)
    database.admit(12605)
    database.now = A_DAY_LATER
    database.refuses(12602, "rolled back or replaced")


def test_a_release_that_never_became_the_beta_refuses(database):
    register_release_manifest(_manifest(12602), firestore_client=database)
    database.now = A_DAY_LATER
    database.refuses(12602, "no record of becoming the Beta")


def test_a_missing_record_refuses(database):
    for build in (12602, 12603, 12605):
        database.admit(build)
    database.now = A_DAY_LATER
    for generation, reason in ((26, "no record"), (27, "without a gap"), (28, "without a gap")):
        path = (BETA_HISTORY_COLLECTION, f"{generation:08d}")
        record = database.rows.pop(path)
        database.refuses(12602, reason)
        database.rows[path] = record
    database.promote(12602)


@pytest.mark.parametrize("generation", [26, 27])
@pytest.mark.parametrize(
    "broken",
    [
        {"schema_version": 2},
        {"platform": "windows"},
        {"channel": "stable"},
        {"generation": 28},
        {"committed_at": "2026-12-26T10:59:45Z"},
        {"committed_at": None},
        {"operation": None},
    ],
)
def test_a_record_that_is_not_exactly_a_beta_move_refuses(database, generation, broken):
    database.admit(12602)
    database.admit(12603)
    database.now = A_DAY_LATER
    database.rows[(BETA_HISTORY_COLLECTION, f"{generation:08d}")].update(broken)
    database.refuses(12602, "unreadable|rolled back or replaced|without a gap")


def test_a_record_under_another_name_refuses(database):
    database.admit(12602)
    database.now = A_DAY_LATER
    database.rows[(BETA_HISTORY_COLLECTION, "26")] = database.rows.pop((BETA_HISTORY_COLLECTION, "00000026"))
    database.refuses(12602, "unreadable")


def test_a_present_beta_that_the_records_do_not_explain_refuses(database):
    database.admit(12602)
    database.admit(12603)
    database.now = A_DAY_LATER
    beta = dict(database.rows[BETA])
    for broken in ({"generation": 28}, {"generation": 26}, {"generation": None}, {"release_id": _tag(12602)}):
        database.rows[BETA] = {**beta, **broken}
        database.refuses(12602, "without a gap|generation must be|not the last recorded")
    del database.rows[BETA]
    database.refuses(12602, "generation must be")


def test_a_manifest_that_is_not_the_recorded_one_refuses(database):
    database.admit(12602)
    database.now = A_DAY_LATER
    path = (MANIFESTS_COLLECTION, _tag(12602))
    for other in (_manifest(12601), {**_manifest(12602), "zip_sha256": f"sha256:{'9' * 64}"}):
        database.rows[path] = other
        database.refuses(12602, "not the one that became the Beta")


def test_the_usual_rules_for_stable_still_hold(database):
    database.admit(12602)
    database.now = A_DAY_LATER
    database.refuses(12602, "generation mismatch", expected_generation=7)
    database.refuses(12602, "promote only", operation="repoint", expected_current_release_id=_tag(12585))
    database.rows[STABLE]["build_number"] = 12602
    database.refuses(12602, "roll-forward only")
