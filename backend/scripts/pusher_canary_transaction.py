"""Journal and compare-and-swap the route owned by a single Pusher dispatch."""

from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from pathlib import Path
import re
from typing import Protocol

from scripts.pusher_canary_routes import (
    DISPATCH_ID,
    Route,
    RouteIdentity,
    RouteSnapshot,
    plan_restore,
    plan_write,
)

DIGEST_IMAGE = re.compile(r'[^\s@]+@sha256:[a-f0-9]{64}')


@dataclass(frozen=True)
class Incumbent:
    deployment: str
    deployment_uid: str
    generation: int
    image: str
    helm_release: str
    helm_revision: int

    def __post_init__(self):
        if (
            not all((self.deployment, self.deployment_uid, self.helm_release))
            or type(self.generation) is not int
            or self.generation < 1
            or type(self.helm_revision) is not int
            or self.helm_revision < 1
            or not DIGEST_IMAGE.fullmatch(self.image)
        ):
            raise ValueError('incumbent deployment, digest or Helm identity is incomplete')


@dataclass(frozen=True)
class Journal:
    dispatch: str
    saved: RouteSnapshot
    incumbent: Incumbent

    def __post_init__(self):
        if not DISPATCH_ID.fullmatch(self.dispatch) or self.saved.route.share:
            raise ValueError('dispatch requires a stable incumbent route')

    def write(self, path: Path):
        """Publish a complete journal before the first patch, including for cancellation."""
        if path.exists():
            raise ValueError('Pusher dispatch journal already exists')
        scratch = path.with_suffix('.tmp')
        with scratch.open('x', encoding='utf-8') as stream:
            json.dump(asdict(self), stream, sort_keys=True)
        scratch.replace(path)

    @classmethod
    def read(cls, path: Path) -> 'Journal':
        data = json.loads(path.read_text())
        saved = data['saved']
        encoded = saved['encoded']
        snapshot = RouteSnapshot(
            RouteIdentity(**saved['identity']), saved['version'], encoded, Route(**json.loads(encoded))
        )
        return cls(data['dispatch'], snapshot, Incumbent(**data['incumbent']))


class RouteStore(Protocol):
    def read(self, identity: RouteIdentity) -> RouteSnapshot: ...
    def patch(self, identity: RouteIdentity, operations: list[dict]) -> None: ...


def transition(store: RouteStore, journal: Journal, expected: RouteSnapshot, desired: Route) -> RouteSnapshot:
    if desired.dispatch and desired.dispatch != journal.dispatch:
        raise ValueError('cannot write another Pusher dispatch')
    if expected.identity != journal.saved.identity:
        raise ValueError('Pusher route identity differs from journal')
    if expected.route.dispatch and expected.route.dispatch != journal.dispatch:
        raise ValueError('current Pusher route belongs to another dispatch')
    store.patch(expected.identity, plan_write(expected, expected.route, desired))
    observed = store.read(expected.identity)
    if observed.encoded != desired.encode():
        raise ValueError('Pusher route write readback differs')
    return observed


def restore(store: RouteStore, journal: Journal, *, reassert: bool = False) -> RouteSnapshot:
    """Restore only this dispatch. Retry callers can read back an already restored route."""
    saved = journal.saved
    current = store.read(saved.identity)
    if reassert and current != saved:
        raise ValueError('incumbent route changed before rollback readiness')
    if reassert or current.encoded != saved.encoded:
        if not reassert and current.route.dispatch != journal.dispatch:
            raise ValueError('refusing to restore a route outside the journaled dispatch')
        store.patch(saved.identity, plan_restore(current, current.route, saved, journal.dispatch))
        current = store.read(saved.identity)
    if current.encoded != saved.encoded:
        raise ValueError('recorded Pusher route did not restore exactly')
    return current


def route_receipt(snapshot: RouteSnapshot) -> dict:
    return {
        'uid': snapshot.identity.uid,
        'version': snapshot.version,
        'fingerprint': sha256(snapshot.encoded.encode()).hexdigest(),
        **asdict(snapshot.route),
    }
