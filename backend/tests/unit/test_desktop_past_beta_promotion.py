"""Stable may take an earlier Beta only when the write itself sees that Beta just moved forward since.

The history comes from the real admission, rollback and emergency functions. The same check runs against
Google's Firestore emulator in testing/desktop_beta_admission/firestore_contention_test.py.
"""

from datetime import datetime, timedelta, timezone

import pytest
from fakeredis import FakeRedis

from database import redis_db
from database.desktop_beta_breakglass import emergency_rollout_beta, rollback_beta
from database.desktop_update_channels import (
    BETA_BREAKGLASS_AUDITS_COLLECTION,
    CHANNELS_COLLECTION,
    MANIFESTS_COLLECTION,
    admit_qualified_beta_manifest,
    capture_beta_admission,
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

ADMITTED = datetime(2026, 12, 26, 10, 59, 45, 19888, tzinfo=timezone.utc)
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


class _Query:
    """A whole collection, or its builds above one number, read in a transaction."""

    def __init__(self, database, name, above=None):
        self._database, self._name, self._above = database, name, above

    def select(self, fields):
        assert fields == ["build_number"]
        return self

    def stream(self, *, transaction):
        assert transaction._database is self._database
        transaction._assert_read_allowed()
        for path, row in list(self._database.rows.items()):
            if path[0] == self._name and (self._above is None or row.get("build_number", 0) > self._above):
                yield StrictFirestoreSnapshot(row)


class _Collection(StrictFirestoreCollection):
    def document(self, name):
        return _Document(self._database, (*self._path, name))

    def where(self, *, filter):
        assert (filter.field_path, filter.op_string) == ("build_number", ">")
        return _Query(self._database, self._path[0], filter.value)

    def stream(self, *, transaction):
        return _Query(self._database, self._path[0]).stream(transaction=transaction)


class _Document(StrictFirestoreDocument):
    def get(self, transaction=None):
        snapshot = super().get(transaction)
        snapshot.create_time = self._database.created if snapshot.exists else None
        snapshot.read_time = self._database.now
        return snapshot


class _Database(StrictFirestore):
    """StrictFirestore with the database's own times and the two collection reads of this check."""

    created = ADMITTED
    now = ADMITTED + timedelta(hours=24)

    def collection(self, name):
        return _Collection(self, (name,))

    def admit(self, build):
        """Beta takes this build the ordinary way. Returns the generation it got."""
        reserve_beta_candidate(_tag(build), firestore_client=self)
        set_beta_admission_enabled(True, firestore_client=self)
        control = capture_beta_admission(_tag(build), firestore_client=self)["control_generation"]
        receipt = admit_qualified_beta_manifest(_manifest(build), control_generation=control, firestore_client=self)
        return receipt["pointer"]["generation"]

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
        # The operator's clock is a second behind the database: only generations may order incidents.
        clock = ADMITTED - timedelta(seconds=1)
        if not emergency:
            return rollback_beta(request, firestore_client=self, now=clock)
        forced = _manifest(
            build,
            qualification_tier="emergency",
            qualification_passed=False,
            qualification_evidence_asset="desktop-smoke-result.json",
        )
        return emergency_rollout_beta(request, forced, firestore_client=self, now=clock)

    def promote(self, build, past_beta_generation, **kwargs):
        return promote_channel(
            "macos",
            "stable",
            _tag(build),
            expected_generation=kwargs.pop("expected_generation", 8),
            past_beta_generation=past_beta_generation,
            firestore_client=self,
            **kwargs,
        )

    def refuses(self, build, past_beta_generation, reason):
        with pytest.raises(ValueError, match=reason):
            self.promote(build, past_beta_generation)
        assert self.rows[STABLE]["release_id"] == _tag(12585)


@pytest.fixture
def database(monkeypatch):
    cache = FakeRedis()
    monkeypatch.setattr(redis_db, "request_deadline_redis_client", lambda: cache)
    result = _Database({STABLE: {"release_id": _tag(12585), "build_number": 12585, "generation": 8}})
    # An old emergency Beta, long before the releases in question.
    result.admit(12156)
    result.incident(12157, emergency=True)
    result.admit(12601)
    return result


@pytest.mark.parametrize("newer", [(), (12603,), (12603, 12605)])
def test_a_day_old_beta_with_only_ordinary_newer_ones_becomes_stable(database, newer):
    generation = database.admit(12602)
    for build in newer:
        database.admit(build)

    pointer = database.promote(12602, generation)

    assert (pointer["release_id"], pointer["generation"]) == (_tag(12602), 9)
    assert database.rows[STABLE] == pointer
    assert database.promote(12602, generation) == pointer


def test_the_day_is_counted_by_the_database_alone(database):
    generation = database.admit(12602)
    database.now = ADMITTED + timedelta(hours=24) - timedelta(microseconds=1)
    database.refuses(12602, generation, "less than 24 hours")
    for missing in ("now", "created"):
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(database, missing, None)
            database.refuses(12602, generation, "age of the earlier Beta is unknown")


@pytest.mark.parametrize("back_to", [12601, 12602, 12603])
@pytest.mark.parametrize("afterwards", [(), (12606,), (12606, 12607, 12608)])
def test_a_rollback_since_then_refuses_for_good(database, back_to, afterwards):
    generation = database.admit(12602)
    database.admit(12603)
    database.admit(12605)
    database.incident(back_to)
    for build in afterwards:
        database.admit(build)

    database.refuses(12602, generation, "did not only move forward")
    # A caller who names the generation of the rollback itself, or any other, gets no further.
    for guess in range(generation, database.rows[BETA]["generation"] + 1):
        database.refuses(12602, guess, "did not only move forward|rollback or emergency Beta")


def test_an_emergency_beta_since_then_refuses(database):
    generation = database.admit(12602)
    database.incident(12604, emergency=True)
    database.admit(12605)
    database.refuses(12602, generation, "rollback or emergency Beta was recorded")


def test_a_record_without_a_readable_generation_refuses(database):
    generation = database.admit(12602)
    path = next(path for path in database.rows if path[0] == BETA_BREAKGLASS_AUDITS_COLLECTION)
    for broken in (None, "", -1, True, [7]):
        database.rows[path]["resulting_generation"] = broken
        database.refuses(12602, generation, "generation must be")
    del database.rows[path]["resulting_generation"]
    database.refuses(12602, generation, "generation must be")


def test_a_missing_or_unreadable_beta_refuses(database):
    generation = database.admit(12602)
    database.rows[BETA]["generation"] = None
    database.refuses(12602, generation, "generation must be")
    del database.rows[BETA]
    database.refuses(12602, generation, "generation must be")


def test_a_wrong_generation_or_a_release_that_never_was_the_beta_refuses(database):
    generation = database.admit(12602)
    register_release_manifest(_manifest(12603), firestore_client=database)
    database.refuses(12602, generation, "did not only move forward")
    del database.rows[(MANIFESTS_COLLECTION, _tag(12603))]
    for wrong in (0, generation - 1, generation + 1):
        database.refuses(12602, wrong, "did not only move forward")


def test_the_usual_rules_for_stable_still_hold(database):
    generation = database.admit(12602)
    with pytest.raises(ValueError, match="generation mismatch"):
        database.promote(12602, generation, expected_generation=7)
    with pytest.raises(ValueError, match="promote only"):
        database.promote(12602, generation, operation="repoint", expected_current_release_id=_tag(12585))
    database.rows[STABLE]["build_number"] = 12602
    with pytest.raises(ValueError, match="roll-forward only"):
        database.promote(12602, generation)
