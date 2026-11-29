"""Plan guarded Pusher gateway route writes from a pinned ConfigMap readback."""

from dataclasses import asdict, dataclass
import json
import re

from scripts.pusher_canary_guard import STAGES

SHARES = (0, *STAGES, 100)
SLOTS = frozenset(('a', 'b'))
MAX_ROUTE_LEASE_SECONDS = 120
ROUTE_KEY = 'route.json'
DISPATCH_ID = re.compile(r'[a-zA-Z0-9_-]{1,64}')


@dataclass(frozen=True)
class Route:
    stable: str
    share: int = 0
    dispatch: str = ''
    lease_until: int = 0
    dispatch_until: int = 0

    def __post_init__(self):
        if self.stable not in SLOTS or type(self.share) is not int or self.share not in SHARES:
            raise ValueError('invalid Pusher route slot or share')
        if type(self.lease_until) is not int or type(self.dispatch_until) is not int:
            raise ValueError('invalid Pusher route lease')
        if type(self.dispatch) is not str:
            raise ValueError('invalid Pusher route dispatch')
        if self.share == 0:
            if self.dispatch or self.lease_until or self.dispatch_until:
                raise ValueError('stable route must have no weighted dispatch or lease')
        elif not DISPATCH_ID.fullmatch(self.dispatch) or self.lease_until <= 0:
            raise ValueError('weighted route must identify a dispatch and lease deadline')
        if self.dispatch_until and self.dispatch_until < self.lease_until:
            raise ValueError('Pusher lease extends beyond its dispatch expiry')

    @property
    def candidate(self) -> str:
        return 'b' if self.stable == 'a' else 'a'

    def slot(self, draw: int, now: int) -> str:
        """Choose once per new upgrade. Existing sockets retain their upstream."""
        if type(draw) is not int or not 0 <= draw < 100:
            raise ValueError('invalid Pusher route draw')
        if now < self.lease_until and draw < self.share:
            return self.candidate
        return self.stable

    def encode(self) -> str:
        return json.dumps(asdict(self), sort_keys=True, separators=(',', ':'))


@dataclass(frozen=True)
class RouteIdentity:
    namespace: str
    name: str
    uid: str


@dataclass(frozen=True)
class RouteSnapshot:
    identity: RouteIdentity
    version: str
    encoded: str
    route: Route

    @classmethod
    def read(cls, obj: dict, identity: RouteIdentity) -> 'RouteSnapshot':
        metadata = obj['metadata']
        actual = RouteIdentity(metadata['namespace'], metadata['name'], metadata['uid'])
        version = metadata['resourceVersion']
        if obj['kind'] != 'ConfigMap' or not identity.uid or actual != identity or not version:
            raise ValueError('Pusher route identity or version changed')
        encoded = obj['data'][ROUTE_KEY]
        return cls(actual, version, encoded, Route(**json.loads(encoded)))


def plan_write(snapshot: RouteSnapshot, expected: Route, desired: Route) -> list[dict]:
    """Generate a CAS patch confined to the single rollout route entry."""
    if snapshot.route != expected:
        raise ValueError('live Pusher route differs from the expected stage')
    return [
        {'op': 'test', 'path': '/metadata/uid', 'value': snapshot.identity.uid},
        {'op': 'test', 'path': '/metadata/resourceVersion', 'value': snapshot.version},
        {'op': 'test', 'path': '/data/route.json', 'value': snapshot.encoded},
        {'op': 'replace', 'path': '/data/route.json', 'value': desired.encode()},
    ]


def advance(expected: Route, dispatch: str, target_share: int, now: int, *, dispatch_until: int | None = None) -> Route:
    """Advance one reviewed stage or renew that stage's route lease."""
    if type(target_share) is not int or target_share not in SHARES[1:]:
        raise ValueError('target share is outside the reviewed Pusher stage plan')
    if expected.share and (expected.dispatch != dispatch or now >= expected.lease_until):
        raise ValueError('weighted route lease expired or is owned by another dispatch')
    if SHARES.index(target_share) - SHARES.index(expected.share) not in (0, 1):
        raise ValueError('Pusher route must advance by one stage')
    if expected.share and dispatch_until is not None and dispatch_until != expected.dispatch_until:
        raise ValueError('Pusher dispatch expiry cannot be changed')
    outer_expiry = expected.dispatch_until if dispatch_until is None else dispatch_until
    lease_until = now + MAX_ROUTE_LEASE_SECONDS
    if outer_expiry:
        lease_until = min(lease_until, outer_expiry)
    if lease_until <= now:
        raise ValueError('Pusher dispatch expired')
    return Route(expected.stable, target_share, dispatch, lease_until, outer_expiry)


def finalize(expected: Route, dispatch: str, now: int) -> Route:
    """Make the candidate stable after 100% readback, before incumbent retirement."""
    if expected.share != 100 or expected.dispatch != dispatch or now >= expected.lease_until:
        raise ValueError('Pusher route must have a live 100% dispatch before finalizing')
    return Route(expected.candidate)


def plan_restore(snapshot: RouteSnapshot, expected: Route, saved: RouteSnapshot, dispatch: str) -> list[dict]:
    """Reassert the exact saved route bytes against the current object version."""
    if saved.identity != snapshot.identity or saved.route != Route(expected.stable):
        raise ValueError('saved Pusher route is not the original incumbent route')
    if expected.share and expected.dispatch != dispatch:
        raise ValueError('cannot restore another Pusher dispatch')
    patch = plan_write(snapshot, expected, saved.route)
    patch[-1]['value'] = saved.encoded
    return patch
