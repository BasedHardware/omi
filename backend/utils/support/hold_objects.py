"""Generation-bound storage manifests for operator legal holds. Metadata only."""

from __future__ import annotations

from contextlib import contextmanager
from threading import Lock
from time import monotonic
from typing import Any, Iterator

from google.api_core.exceptions import AlreadyExists, FailedPrecondition, PreconditionFailed
from google.cloud.firestore_v1 import LastUpdateOption, SERVER_TIMESTAMP

from database.batch_pipeline_privacy import privacy_owner_key
from database.support_actions import digest


class HoldCommandError(RuntimeError):
    pass


_LEASE_SECONDS = 300


class Guard:
    """One owner, one audited operation. A stale worker must reacquire before resuming."""

    def __init__(self, client: Any, uid: str, action_id: str) -> None:
        self.client, self.uid, self.action_id = client, uid, action_id
        self._lock = Lock()
        self.releasing = False
        self._writing = False
        self.uncertain = False
        self._ref = client.document(f"legal_holds/{uid}/object_manifests/operation")
        self._start = monotonic()
        payload = {"action_id": action_id, "heartbeat": SERVER_TIMESTAMP}
        try:
            acquired = self._ref.create(payload)
        except AlreadyExists:
            previous = self._ref.get()
            if previous.exists and (previous.to_dict() or {}).get("writing"):
                raise HoldCommandError(
                    "storage hold operation in progress or interrupted; reconcile writes before retry"
                )
            if not previous.exists or (previous.read_time - previous.update_time).total_seconds() < _LEASE_SECONDS:
                raise HoldCommandError("storage hold operation in progress") from None
            try:
                acquired = self._ref.update(payload, option=LastUpdateOption(previous.update_time))
            except FailedPrecondition:
                raise HoldCommandError("storage hold operation changed; retry") from None
        self._version = acquired.update_time

    def authorize_release(self) -> None:
        self.check()
        action: dict[str, Any] = self.client.document(f"support_actions/{self.action_id}").get().to_dict() or {}
        if (
            action.get("command") != "hold release"
            or action.get("outcome") != "started"
            or action.get("apply") is not True
            or action.get("args_digest")
            not in {
                digest({"uid": self.uid}),
                digest({"group": "hold", "action": "release", "uid": self.uid}),
            }
        ):
            raise HoldCommandError("storage hold release requires an audited release for this owner")
        self.releasing = True

    def begin_writes(self) -> None:
        """Pin by server version before the first external write. No takeover while writes may land."""
        self.check()
        with self._lock:
            if not self._writing:
                pinned = self._ref.update({"writing": True}, option=LastUpdateOption(self._version))
                self._version = pinned.update_time
                self._writing = True

    def check(self) -> None:
        # Renew before half the lease remains. Reserve time for one bounded metadata RPC.
        with self._lock:
            now = monotonic()
            if self.uncertain:
                raise HoldCommandError("reconcile uncertain storage hold writes before retry")
            if self._version is None or now - self._start >= _LEASE_SECONDS - 60:
                raise HoldCommandError("storage hold lease expired; restart from current state")
            if now - self._start >= _LEASE_SECONDS / 2:
                renewed = self._ref.update({"heartbeat": SERVER_TIMESTAMP}, option=LastUpdateOption(self._version))
                self._version = renewed.update_time
                self._start = now
                if monotonic() - now >= _LEASE_SECONDS - 60:
                    raise HoldCommandError("storage hold renewal timed out")

    def close(self) -> None:
        with self._lock:
            version, self._version = self._version, None
            if not self.uncertain:
                self._ref.delete(option=LastUpdateOption(version))


@contextmanager
def serialize(client: Any, uid: str, action_id: str) -> Iterator[Guard]:
    """A release must not overlap a refresh that would skip already marked objects."""
    if not uid or "/" in uid or not action_id:
        raise HoldCommandError("invalid hold owner or action")
    guard = Guard(client, uid, action_id)
    try:
        guard.check()
        yield guard
        guard.check()
    finally:
        guard.close()


def _manifest(
    client: Any,
    uid: str,
    bucket: str,
    blob: Any,
    marker: dict[str, Any],
    *,
    release: bool,
) -> tuple[Any, dict[str, Any]]:
    if set(marker) != {
        "legal_hold_owner",
        "legal_hold_uid",
        "legal_hold_ticket",
        "legal_hold_placed_at",
        "legal_hold_prior_temporary_hold",
    }:
        raise HoldCommandError("invalid storage hold identity")
    existing = blob.metadata or {}
    if release and any(existing.get(k) != v for k, v in marker.items()):
        raise HoldCommandError("invalid storage hold identity")
    if not release and any(k in existing for k in marker):
        raise HoldCommandError("invalid storage hold identity")
    if marker.get("legal_hold_owner") != "support_legal_hold" or marker.get("legal_hold_uid") != uid:
        raise HoldCommandError("invalid storage hold identity")
    prefixes = (
        f"playback/{uid}/",
        f"batch-pipeline/batch_pipeline_prod/session-staging/owners/{privacy_owner_key(uid)}/",
    )
    if not blob.name.startswith(prefixes) or blob.bucket.name != bucket:
        raise HoldCommandError("invalid storage hold identity")
    generation, meta = blob.generation, blob.metageneration
    if not all(type(n) is int and n > 0 for n in (generation, meta)):
        raise HoldCommandError("invalid storage hold identity")
    if not all(isinstance(v, str) and v for v in marker.values()):
        raise HoldCommandError("invalid storage hold identity")
    prior = marker["legal_hold_prior_temporary_hold"]
    if prior not in ("True", "False"):
        raise HoldCommandError("invalid storage hold identity")
    if not release and prior != str(bool(blob.temporary_hold)):
        raise HoldCommandError("invalid storage hold identity")
    held_meta = meta if release else meta + 1
    identity = {
        "bucket": bucket,
        "name_digest": digest(blob.name),
        "generation": generation,
        "before_metageneration": held_meta - 1,
        "held_metageneration": held_meta,
        "marker_digest": digest(marker),
        "prior_hold": prior == "True",
    }
    # The marker digest includes the original uid, case and placement timestamp.
    # A refreshed hold may have a new ticket. Never reconstruct proof from a listing.
    ref = client.document(f"legal_holds/{uid}/object_manifests/{digest(identity)}")
    return ref, identity


def verified(client: Any, uid: str, bucket: str, blob: Any, marker: dict[str, Any]) -> bool:
    """Recompute the exact original proof, including all placement markers."""
    try:
        ref, identity = _manifest(client, uid, bucket, blob, marker, release=True)
        proof: dict[str, Any] = ref.get().to_dict() or {}
        return bool(proof.get("action_id")) and proof.get("identity") == identity and blob.temporary_hold is True
    except Exception:  # Missing or unreadable evidence never authorizes release.
        return False


def patch(guard: Guard, bucket: str, blob: Any, marker: dict[str, Any], *, release: bool) -> bool:
    guard.check()
    if release != guard.releasing:
        return False
    generation, meta = blob.generation, blob.metageneration
    if release:
        if not verified(guard.client, guard.uid, bucket, blob, marker):
            return False
    else:
        ref, identity = _manifest(guard.client, guard.uid, bucket, blob, marker, release=False)
        try:
            ref.create({"action_id": guard.action_id, "identity": identity})
        except AlreadyExists:
            previous: dict[str, Any] = ref.get().to_dict() or {}
            if not previous.get("action_id") or previous.get("identity") != identity:
                return False
    prior = marker["legal_hold_prior_temporary_hold"]
    blob.metadata = {key: None for key in marker} if release else marker
    blob.temporary_hold = prior == "True" if release else True
    guard.begin_writes()
    try:
        blob.patch(if_generation_match=generation, if_metageneration_match=meta, retry=None, timeout=30)
    except PreconditionFailed:
        return False
    except BaseException:
        # An ambiguous response may be a committed write. A different revision never proves this patch.
        try:
            guard.check()
            blob.reload(if_generation_match=generation, if_metageneration_match=meta + 1, retry=None, timeout=30)
        except BaseException:
            guard.uncertain = True
            raise
    actual = blob.metadata or {}
    matched = (
        blob.generation == generation
        and blob.metageneration == meta + 1
        and bool(blob.temporary_hold) == (prior == "True" if release else True)
        and all((key not in actual if release else actual.get(key) == value) for key, value in marker.items())
    )
    if not matched:
        guard.uncertain = True
    return matched
