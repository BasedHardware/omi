import re
import hashlib
from dataclasses import dataclass
from typing import Optional, Tuple, List, Dict

from fastapi import APIRouter, HTTPException, Request
from enum import Enum
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from config.app_channel import APP_CHANNEL_HEADER, APP_CHANNELS, app_channel
from utils.github_releases import get_omi_github_releases, extract_key_value_pairs
import logging

logger = logging.getLogger(__name__)


class DeviceModel(int, Enum):
    OMI_DEVKIT_1 = 1
    OMI_DEVKIT_2 = 2
    OPEN_GLASS = 3
    OMI_CV1 = 4
    OMI_GLASS = 5


router = APIRouter()


class FirmwareVersionResponse(BaseModel):
    version: str | None = None
    min_version: str | None = None
    min_app_version: str | None = None
    min_app_version_code: str | None = None
    zip_url: str | None = None
    draft: bool = False
    ota_update_steps: List[str] = Field(default_factory=list)
    is_legacy_secure_dfu: bool = True
    changelog: str | List[str] = ''


# Firmware release tag pattern — matches Omi_CV1_v3.0.15, Omi_DK2_v2.0.10, OmiGlass_v2.3.2, etc.
FIRMWARE_TAG_PATTERN = re.compile(
    r'^(?:Omi_CV1|Omi_DK2|OmiGlass|OpenGlass|Friend)_v[0-9]+(?:\.[0-9]+){1,2}$',
    re.IGNORECASE,
)


# Device Model Number
# - DK2: Omi DevKit 2
# - DK1: Friend | Friend DevKit 1
# - OpenGlass: OpenGlass
# - Omi_CV1: Omi CV 1
# - OMI_GLASS: OMI Glass
def _get_device_by_model_number(device_model: str):
    if device_model in ['Omi DevKit 2']:
        return DeviceModel.OMI_DEVKIT_2
    if device_model in ['Friend DevKit 1', 'Friend']:
        return DeviceModel.OMI_DEVKIT_1
    if device_model in ['OpenGlass']:
        return DeviceModel.OPEN_GLASS
    if device_model in ['Omi CV 1']:
        return DeviceModel.OMI_CV1
    if device_model in ['OMI Glass', 'OmiGlass']:
        return DeviceModel.OMI_GLASS
    if device_model in ['nrf5340']:
        return DeviceModel.OMI_CV1

    return None


def _parse_firmware_version(version_str: Optional[str]) -> Optional[Tuple[int, ...]]:
    """
    Parses a firmware version string (e.g., "v1.2.3" or "1.2.3") into a tuple of integers.
    Valid build metadata is ignored for version comparison.
    Returns None for empty/invalid/unparsable strings. Callers MUST treat None as
    "version unknown" — not as (0, 0, 0) — otherwise an empty current_firmware
    matches every legacy release and surfaces a stale upgrade prompt to users
    whose actual firmware is current.
    """
    if not version_str or not isinstance(version_str, str):
        return None

    cleaned = version_str.replace('\x00', '').strip()
    if not cleaned:
        return None

    if cleaned.startswith(('v', 'V')):
        cleaned = cleaned[1:]

    version, separator, build = cleaned.partition('+')
    if separator:
        if not re.fullmatch(r'(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}', version):
            return None
        if not re.fullmatch(r'[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*', build):
            return None

    parts = version.split('.')

    version_tuple = []
    for part in parts:
        try:
            version_tuple.append(int(part))
        except ValueError:
            return None

    # Pad with zeros if less than 3 parts for consistent comparison (e.g., 1.2 -> 1.2.0)
    while len(version_tuple) < 3:
        version_tuple.append(0)

    return tuple(version_tuple)


def _get_release_prefix(device: DeviceModel) -> str:
    """Map device model to GitHub release tag prefix."""
    if device == DeviceModel.OMI_DEVKIT_2:
        return "Omi_DK2"
    elif device == DeviceModel.OPEN_GLASS:
        return "OpenGlass"
    elif device == DeviceModel.OMI_CV1:
        return "Omi_CV1"
    elif device == DeviceModel.OMI_GLASS:
        return "OmiGlass"
    return "Friend"


# Release audience keys. A release that names an audience goes to that audience
# whatever its rollout_percent, so it can be published at 0% and reach only
# testers:
#   allow_uid_sha256: comma-separated hex SHA-256 of Firebase uids. Hashes, not
#     uids, because release bodies are public.
#   channels: comma-separated X-Omi-App-Channel values, e.g. "beta" for TestFlight
#     and non-production builds. While set, nobody outside these channels or the
#     allowlist gets the release, so remove it to roll out to everyone.
# A malformed audience value fails closed.
REQUIRED_BOOTLOADER_KEY = 'required_bootloader_sha256'
_BOOTLOADER_SHA256_PATTERN = re.compile(r'[0-9a-f]{64}')


AUDIENCE_UIDS_KEY = 'allow_uid_sha256'
AUDIENCE_CHANNELS_KEY = 'channels'
# Comma-separated device_id values (already the hex SHA-256 of the DIS serial).
# An account can own several pendants, so this narrows an allowlist to units:
# with allow_uid_sha256 or channels, both must match.
AUDIENCE_DEVICES_KEY = 'allow_device_sha256'
# Comma-separated peripheral_id values: the hex SHA-256 of the Bluetooth
# identifier the app connects to (Android: the identity address; iOS: the
# CoreBluetooth identifier for that phone), which firmware without a DIS serial
# (3.0.21) still exposes. A unit matches on either list.
AUDIENCE_PERIPHERALS_KEY = 'allow_peripheral_sha256'
_UID_SHA256_PATTERN = re.compile(r'^[0-9a-f]{64}$')

# CV1 firmware from 3.0.28 accepts only an encrypted, bonded link. It is safe to
# offer only to an app build that can pair, on a qualified loader, inside the
# release audience. Such a release must declare both app floors and a bootloader
# guard, and every offer path enforces them, a named-version request included.
# Its rollout_percent must be explicit. Until the body says rollout_stage:ramp
# it reaches only its pilot, owner AND unit (the owner allowlist and a unit
# allowlist must be declared and both must match), at rollout_percent 0.
SECURE_LINK_FIRMWARE_FROM = {'Omi_CV1': (3, 0, 28)}

# Bench-measured installed loaders for units whose firmware cannot report one
# (3.0.21 has no loader identity characteristic): comma-separated
# <unit>=<loader sha256> pairs, where <unit> is a device_id or a peripheral_id,
# measured on the jig and bound to the unit. A unit listed twice, two
# identities of one request with different loaders, or a reported digest that
# disagrees all fail closed; an unmeasured unit stays out.
MEASURED_LOADER_KEY = 'measured_bootloader_sha256'
# The explicit transition out of the owner+unit pilot: only rollout_stage:ramp
# opens percentage cohorts or a 100% rollout of a secure-link release.
ROLLOUT_STAGE_KEY = 'rollout_stage'
ROLLOUT_STAGE_PILOT = 'pilot'
ROLLOUT_STAGE_RAMP = 'ramp'
APP_VERSION_FLOOR_KEY = 'minimum_app_version'
APP_BUILD_FLOOR_KEY = 'minimum_app_version_code'
APP_PLATFORMS = ('ios', 'android')


@dataclass(frozen=True)
class ReleaseAudience:
    """Who is asking: the hashed uid when the request was authenticated, and the app channel."""

    uid_sha256: Optional[str] = None
    channel: str = 'unknown'


@dataclass(frozen=True)
class AppClient:
    """The calling app build, from X-App-Platform, X-App-Version and X-App-Build."""

    platform: Optional[str] = None
    version: Optional[Tuple[int, ...]] = None
    build: Optional[int] = None


def _request_app_client(request: Optional[Request]) -> AppClient:
    if request is None:
        return AppClient()
    platform = (request.headers.get('x-app-platform') or '').strip().lower()
    version = _parse_firmware_version((request.headers.get('x-app-version') or '').split('+', 1)[0])
    raw_build = (request.headers.get('x-app-build') or '').strip()
    build = int(raw_build) if re.fullmatch(r'[0-9]{1,9}', raw_build) else None
    return AppClient(platform=platform if platform in APP_PLATFORMS else None, version=version, build=build)


def _app_floor(kv: Dict, key: str, platform: Optional[str]):
    """A platform override (key_ios, key_android) wins over the shared floor."""
    if platform and f'{key}_{platform}' in kv:
        return kv[f'{key}_{platform}']
    return kv.get(key)


def _is_secure_link_release(release_prefix: str, release_tuple: Tuple[int, ...]) -> bool:
    floor = SECURE_LINK_FIRMWARE_FROM.get(release_prefix)
    return floor is not None and release_tuple >= floor


def _secure_link_offer_allowed(kv: Dict, client: Optional[AppClient]) -> bool:
    """A secure-link release needs a declared loader guard and app floors the caller meets.

    The guard's value is checked against the installed loader by _bootloader_is_eligible.
    A missing floor, a missing or unparseable app header, or an unknown platform fails closed.
    """
    if REQUIRED_BOOTLOADER_KEY not in kv or client is None or client.platform is None:
        return False
    version_floor = _app_floor(kv, APP_VERSION_FLOOR_KEY, client.platform)
    build_floor = _app_floor(kv, APP_BUILD_FLOOR_KEY, client.platform)
    version_tuple = _parse_firmware_version(version_floor) if isinstance(version_floor, str) else None
    if (
        version_tuple is None
        or not isinstance(build_floor, str)
        or not re.fullmatch(r'[0-9]{1,9}', build_floor.strip())
    ):
        return False
    if client.version is None or client.build is None:
        return False
    return client.version >= version_tuple and client.build >= int(build_floor.strip())


def _parse_list(raw) -> Optional[List[str]]:
    values = [v.strip().lower() for v in str(raw).split(',')]
    if not values or any(not v for v in values):
        return None
    return values


def _unit_hash(value: Optional[str]) -> Optional[str]:
    """A unit identity hash from a request: 64 lowercase hex, or None."""
    unit = (value or '').strip().lower()
    return unit if _UID_SHA256_PATTERN.match(unit) else None


def _unit_lists(kv: Dict) -> Optional[List[Tuple[str, List[str]]]]:
    """The declared unit allowlists as (key, hashes); None when one is malformed."""
    lists = []
    for key in (AUDIENCE_DEVICES_KEY, AUDIENCE_PERIPHERALS_KEY):
        if key in kv:
            units = _parse_list(kv[key])
            if units is None or not all(_UID_SHA256_PATTERN.match(u) for u in units):
                return None
            lists.append((key, units))
    return lists


def _on_unit(kv: Dict, device_id: Optional[str], peripheral_id: Optional[str]) -> bool:
    """The request names a listed unit: its device_id or its peripheral_id."""
    presented = {AUDIENCE_DEVICES_KEY: _unit_hash(device_id), AUDIENCE_PERIPHERALS_KEY: _unit_hash(peripheral_id)}
    return any(presented[key] in units for key, units in _unit_lists(kv) or [])


def _audience_match(
    kv: Dict,
    audience: Optional[ReleaseAudience],
    device_id: Optional[str] = None,
    peripheral_id: Optional[str] = None,
) -> Optional[bool]:
    """True/False for a valid audience policy, None when it is malformed."""
    matched = False
    if AUDIENCE_UIDS_KEY in kv:
        uids = _parse_list(kv[AUDIENCE_UIDS_KEY])
        if uids is None or not all(_UID_SHA256_PATTERN.match(u) for u in uids):
            return None
        matched = matched or bool(audience and audience.uid_sha256 in uids)
    if AUDIENCE_CHANNELS_KEY in kv:
        channels = _parse_list(kv[AUDIENCE_CHANNELS_KEY])
        if channels is None or not set(channels) <= APP_CHANNELS:
            return None
        matched = matched or bool(audience and audience.channel in channels)
    if AUDIENCE_DEVICES_KEY in kv or AUDIENCE_PERIPHERALS_KEY in kv:
        if _unit_lists(kv) is None:
            return None
        on_unit = _on_unit(kv, device_id, peripheral_id)
        narrows = AUDIENCE_UIDS_KEY in kv or AUDIENCE_CHANNELS_KEY in kv
        matched = (matched and on_unit) if narrows else on_unit
    return matched


def _bootloader_declaration_is_valid(body: Optional[str]) -> bool:
    """Do not let the permissive legacy KV parser erase an intended safety gate.

    Guarded metadata uses one block and one key:value per line. Reject ambiguous
    duplicates, misplaced declarations, and malformed/continued lines rather than
    silently turning a guarded release into an unguarded one. Unguarded bodies
    retain the legacy parser's behavior.
    """
    if not isinstance(body, str):
        return True
    declarations = [
        line
        for line in body.replace('<!-- KEY_VALUE_START', '<!-- KEY_VALUE_START\n').splitlines()
        if re.match(r'\s*required_bootloader_sha256\b', line, re.IGNORECASE)
    ]
    if not declarations:
        return True
    blocks = re.findall(r'<!-- KEY_VALUE_START\s*(.*?)\s*KEY_VALUE_END -->', body, re.DOTALL)
    if len(blocks) != 1 or len(declarations) != 1:
        return False
    lines = [line.strip() for line in blocks[0].splitlines() if line.strip()]
    if any(not re.match(r'[A-Za-z_][A-Za-z0-9_]*\s*:', line) for line in lines):
        return False
    guard_lines = [line for line in lines if re.match(r'required_bootloader_sha256\b', line, re.IGNORECASE)]
    if len(guard_lines) != 1 or guard_lines[0].split(':', 1)[0].strip() != REQUIRED_BOOTLOADER_KEY:
        return False
    # The legacy parser splits only on LF. A CR/Unicode separator must not make
    # validation see a guard that extraction then drops or merges into a value.
    kv = extract_key_value_pairs(body)
    return kv.get(REQUIRED_BOOTLOADER_KEY) == guard_lines[0].split(':', 1)[1].strip()


# Keys that decide who gets a release. In a secure-link release each may appear
# once, in the one metadata block: the legacy parser keeps the last of repeated
# keys, so a second line could quietly widen the offer.
_POLICY_KEYS = frozenset(
    {
        'release_firmware_version',
        'minimum_firmware_required',
        'rollout_percent',
        ROLLOUT_STAGE_KEY,
        'blocked',
        AUDIENCE_UIDS_KEY,
        AUDIENCE_CHANNELS_KEY,
        AUDIENCE_DEVICES_KEY,
        AUDIENCE_PERIPHERALS_KEY,
        MEASURED_LOADER_KEY,
        REQUIRED_BOOTLOADER_KEY,
        APP_VERSION_FLOOR_KEY,
        APP_BUILD_FLOOR_KEY,
        *(f'{APP_VERSION_FLOOR_KEY}_{p}' for p in APP_PLATFORMS),
        *(f'{APP_BUILD_FLOOR_KEY}_{p}' for p in APP_PLATFORMS),
    }
)
_LINE_SEPARATORS = re.compile('[\r\x0b\x0c\x85\u2028\u2029]')


def _policy_block_is_unambiguous(body: Optional[str]) -> bool:
    """One metadata block, one key:value per line, each policy key at most once."""
    if not isinstance(body, str) or body.count('KEY_VALUE_START') != 1 or body.count('KEY_VALUE_END') != 1:
        return False
    blocks = re.findall(r'<!-- KEY_VALUE_START\s*(.*?)\s*KEY_VALUE_END -->', body, re.DOTALL)
    if len(blocks) != 1 or _LINE_SEPARATORS.search(blocks[0]):
        return False
    seen = set()
    for line in (line.strip() for line in blocks[0].split('\n')):
        if not line:
            continue
        match = re.match(r'([A-Za-z_][A-Za-z0-9_]*)\s*:', line)
        if not match:
            return False
        key = match.group(1)
        if key.lower() in _POLICY_KEYS and (key not in _POLICY_KEYS or key in seen):
            return False  # repeated, or a near-miss spelling of a policy key
        seen.add(key)
    return True


def _tag_version(tag_name: str) -> Optional[Tuple[int, ...]]:
    match = re.search(r'_v([0-9]+(?:\.[0-9]+){1,2})$', tag_name or '')
    return _parse_firmware_version(match.group(1)) if match else None


_NO_LOADER = ''  # matches no qualified digest


def _effective_loader(
    kv: Dict,
    reported: Optional[str],
    device_id: Optional[str],
    peripheral_id: Optional[str] = None,
    veto: Tuple[Optional[str], ...] = (),
) -> Optional[str]:
    """The installed loader for this request: reported by the unit, else bench-measured for it.

    For a secure-link release the caller passes only the identities that matched
    (_secure_link_offer), so a receipt counts only for the unit it was taken from.
    A receipt for any identity in veto can only disqualify: evidence that disagrees
    about one unit's loader fails closed.
    """
    raw = kv.get(MEASURED_LOADER_KEY)
    if raw is None:
        return reported
    measurements: Dict[str, str] = {}
    for pair in str(raw).split(','):
        unit, separator, loader = pair.strip().partition('=')
        unit, loader = unit.strip().lower(), loader.strip()
        if not separator or not _UID_SHA256_PATTERN.match(unit) or not _BOOTLOADER_SHA256_PATTERN.fullmatch(loader):
            return _NO_LOADER  # a malformed measurement list qualifies nobody
        if unit in measurements:
            return _NO_LOADER  # a unit measured twice is ambiguous in either order
        measurements[unit] = loader
    units = {_unit_hash(device_id), _unit_hash(peripheral_id)} - {None}
    vetoing = {_unit_hash(unit) for unit in veto} - {None}
    evidence = {measurements[unit] for unit in units | vetoing if unit in measurements}
    if len(evidence | ({reported} if reported else set())) > 1:
        return _NO_LOADER  # the unit's identities, or its own report, disagree about its loader
    measured = [measurements[unit] for unit in units if unit in measurements]
    return reported or (measured[0] if measured else None)


def _bootloader_is_eligible(kv: Dict, bootloader_sha256: Optional[str]) -> bool:
    """Opt-in compatibility gate, not authentication or proof of device identity.

    Unknown/legacy firmware cannot establish a qualified loader. Never infer it
    from application version, uid, device id, channel, or a previous update.
    """
    if REQUIRED_BOOTLOADER_KEY not in kv:
        return True
    raw = kv[REQUIRED_BOOTLOADER_KEY]
    if not isinstance(raw, str):
        return False
    qualified = [value.strip() for value in raw.split(',')]
    if not all(_BOOTLOADER_SHA256_PATTERN.fullmatch(value) for value in qualified):
        return False
    return bool(
        isinstance(bootloader_sha256, str)
        and _BOOTLOADER_SHA256_PATTERN.fullmatch(bootloader_sha256)
        and bootloader_sha256 in qualified
    )


def _rollout_percent(kv: Dict, *, require_explicit: bool = False) -> Optional[int]:
    """The release's rollout_percent (default 100), or None when it is malformed or required and absent."""
    if require_explicit and 'rollout_percent' not in kv:
        return None
    raw_percent = str(kv.get('rollout_percent', '100')).strip()
    if not re.fullmatch(r'[0-9]+', raw_percent):
        return None
    percent = int(raw_percent)
    return percent if 0 <= percent <= 100 else None


def _in_cohort(identifier: Optional[str], percent: int) -> bool:
    if percent == 100:
        return True
    if percent == 0 or not identifier or not identifier.strip():
        return False
    # Hash only the identifier, not the release, so expanding the percentage
    # retains existing members and successive releases share the same cohort.
    bucket = int.from_bytes(hashlib.sha256(identifier.encode('utf-8')).digest()[:8], 'big') % 100
    return bucket < percent


def _matched_units(kv: Dict, device_id: Optional[str], peripheral_id: Optional[str]) -> Tuple[Optional[str], ...]:
    """The request's identities that the release's unit allowlists name."""
    presented = {AUDIENCE_DEVICES_KEY: _unit_hash(device_id), AUDIENCE_PERIPHERALS_KEY: _unit_hash(peripheral_id)}
    matched = {key: presented[key] for key, units in _unit_lists(kv) or [] if presented[key] in units}
    return matched.get(AUDIENCE_DEVICES_KEY), matched.get(AUDIENCE_PERIPHERALS_KEY)


def _secure_link_offer(
    kv: Dict,
    audience: Optional[ReleaseAudience],
    device_id: Optional[str],
    peripheral_id: Optional[str],
    reported_loader: Optional[str],
) -> bool:
    """Who gets a secure-link release, and on what loader evidence.

    Pilot (owner AND a listed unit): the loader is the unit's report, or a jig
    receipt keyed by the identity that matched. Everyone else needs
    rollout_stage:ramp, a valid serial hash (device_id) at every percentage,
    100% included, and a loader reported by the unit or measured for that
    serial. A serial-less unit is never offered outside the pilot.
    """
    if not _secure_link_audience(kv, audience, device_id, peripheral_id):
        return False
    owner = bool(
        audience and AUDIENCE_UIDS_KEY in kv and audience.uid_sha256 in (_parse_list(kv[AUDIENCE_UIDS_KEY]) or [])
    )
    presented = (device_id, peripheral_id)
    pilot_ids = _matched_units(kv, device_id, peripheral_id) if owner else (None, None)
    if any(pilot_ids):
        return _bootloader_is_eligible(kv, _effective_loader(kv, reported_loader, *pilot_ids, veto=presented))
    serial = _unit_hash(device_id)
    if serial is None:
        return False
    return _bootloader_is_eligible(kv, _effective_loader(kv, reported_loader, serial, None, veto=presented))


def _secure_link_audience(
    kv: Dict, audience: Optional[ReleaseAudience], device_id: Optional[str], peripheral_id: Optional[str] = None
) -> bool:
    """Owner AND unit for the pilot; percentage cohorts require explicit rollout_stage:ramp."""
    if _audience_match(kv, audience, device_id, peripheral_id) is None:
        return False  # malformed audience
    if AUDIENCE_CHANNELS_KEY in kv and not (audience and audience.channel in _parse_list(kv[AUDIENCE_CHANNELS_KEY])):
        return False  # channels restrict; alone they never grant
    percent = _rollout_percent(kv, require_explicit=True)
    if percent is None:
        return False
    raw_stage = kv.get(ROLLOUT_STAGE_KEY)
    stage = ROLLOUT_STAGE_PILOT if raw_stage is None else str(raw_stage).strip().lower()
    if stage not in (ROLLOUT_STAGE_PILOT, ROLLOUT_STAGE_RAMP):
        return False
    declares_pilot = AUDIENCE_UIDS_KEY in kv and (AUDIENCE_DEVICES_KEY in kv or AUDIENCE_PERIPHERALS_KEY in kv)
    pilot = declares_pilot and bool(
        audience
        and audience.uid_sha256 in _parse_list(kv[AUDIENCE_UIDS_KEY])
        and _on_unit(kv, device_id, peripheral_id)
    )
    if stage == ROLLOUT_STAGE_PILOT:
        return percent == 0 and pilot
    if percent == 100:
        return True
    if not declares_pilot:
        return False
    return pilot or _in_cohort(device_id, percent)


def _has_device_id(device_id: Optional[str]) -> bool:
    return bool(device_id and device_id.strip())


# The account bucket hashes a prefixed identifier, so an account and a pendant
# serial never share a bucket input: device_id values are bare 64-hex digests.
_ACCOUNT_BUCKET_PREFIX = 'account:'


def _rollout_identifier(device_id: Optional[str], audience: Optional[ReleaseAudience]) -> Optional[str]:
    """Who a partial rollout buckets: the pendant when it reports a serial, else the verified account.

    CV1 firmware 3.0.21 and older reports no DIS serial, so those pendants send no device_id;
    they are bucketed by the caller's verified account instead. device_id stays first so
    existing device cohorts never move.
    """
    if _has_device_id(device_id):
        return device_id
    if audience and audience.uid_sha256:
        return _ACCOUNT_BUCKET_PREFIX + audience.uid_sha256
    return None


def _release_is_eligible(
    kv: Dict,
    device_id: Optional[str],
    *,
    ignore_rollout_percent: bool = False,
    audience: Optional[ReleaseAudience] = None,
    bootloader_sha256: Optional[str] = None,
    secure_link: bool = False,
    peripheral_id: Optional[str] = None,
) -> bool:
    """Stable nested cohorts. Missing policy preserves published-release behavior.

    Partial cohorts bucket by device_id, or by the verified account when there is no
    device_id. Clients with neither can receive legacy or 100% releases, never partial cohorts.
    Invalid explicit policies fail closed so a typo cannot expand a rollout.
    Explicit version requests ignore rollout_percent, but always honor blocked.
    """
    blocked = str(kv.get('blocked', 'false')).strip().lower()
    if blocked != 'false':
        return False
    if secure_link:
        return _secure_link_offer(kv, audience, device_id, peripheral_id, bootloader_sha256)
    if not _bootloader_is_eligible(kv, bootloader_sha256):
        return False
    if ignore_rollout_percent:
        return True
    if any(
        key in kv for key in (AUDIENCE_UIDS_KEY, AUDIENCE_CHANNELS_KEY, AUDIENCE_DEVICES_KEY, AUDIENCE_PERIPHERALS_KEY)
    ):
        matched = _audience_match(kv, audience, device_id, peripheral_id)
        if matched is None:
            return False
        if matched:
            return True
        if AUDIENCE_CHANNELS_KEY in kv:
            return False
    percent = _rollout_percent(kv)
    return percent is not None and _in_cohort(_rollout_identifier(device_id, audience), percent)


def _find_candidate_releases(
    releases: List[Dict],
    release_prefix: str,
    current_firmware_tuple: Optional[Tuple[int, ...]] = None,
    device_id: Optional[str] = None,
    *,
    ignore_rollout_percent: bool = False,
    audience: Optional[ReleaseAudience] = None,
    bootloader_sha256: Optional[str] = None,
    client: Optional[AppClient] = None,
    peripheral_id: Optional[str] = None,
    stable: bool = False,
) -> List[Dict]:
    """Filter releases matching the device prefix.

    When current_firmware_tuple is provided, only returns releases newer than
    the current version that meet minimum firmware requirements (update flow).
    When None, returns all valid releases (stable/rollback flow). A secure-link
    release also needs its gates (_secure_link_offer_allowed) and keeps its
    audience and rollout even when ignore_rollout_percent is set. With stable, only
    fully released builds qualify, and device_id serves only as a secure-link
    release's unit evidence, never as a cohort key.
    """
    candidates = []
    for release in releases:
        tag_name = release.get("tag_name", "")

        if (
            release.get("draft")
            or release.get("prerelease")
            or not release.get("published_at")
            or not release.get("tag_name")
        ):
            continue

        regex_pattern = f"^{release_prefix}_v[0-9]+(?:\\.[0-9]+){{1,2}}$"
        if not re.match(regex_pattern, tag_name, re.IGNORECASE):
            continue

        if not _bootloader_declaration_is_valid(release.get("body")):
            continue
        kv = extract_key_value_pairs(release.get("body"))

        release_firmware_version_str = kv.get("release_firmware_version")
        if not release_firmware_version_str:
            continue

        release_firmware_tuple = _parse_firmware_version(release_firmware_version_str)
        # Skip releases with unparseable release_firmware_version metadata.
        if release_firmware_tuple is None:
            continue

        tag_tuple = _tag_version(tag_name)
        secure_link = _is_secure_link_release(release_prefix, release_firmware_tuple) or (
            tag_tuple is not None and _is_secure_link_release(release_prefix, tag_tuple)
        )
        if secure_link and (
            tag_tuple != release_firmware_tuple
            or not _policy_block_is_unambiguous(release.get("body"))
            or not _secure_link_offer_allowed(kv, client)
        ):
            continue
        if stable and secure_link and _rollout_percent(kv, require_explicit=True) != 100:
            continue
        if not _release_is_eligible(
            kv,
            device_id if secure_link or not stable else None,
            ignore_rollout_percent=ignore_rollout_percent,
            audience=audience,
            bootloader_sha256=(
                bootloader_sha256 if secure_link else _effective_loader(kv, bootloader_sha256, device_id, peripheral_id)
            ),
            secure_link=secure_link,
            peripheral_id=peripheral_id,
        ):
            continue

        if current_firmware_tuple is not None:
            # Condition A: Release must be strictly newer than current version
            if not (release_firmware_tuple > current_firmware_tuple):
                continue

            # Condition B: Device must meet minimum firmware requirement
            minimum_firmware_required_str = kv.get("minimum_firmware_required")
            if minimum_firmware_required_str:
                min_req_tuple = _parse_firmware_version(minimum_firmware_required_str)
                # Treat unparseable min_req as no requirement — same as missing key.
                if min_req_tuple is not None and not (current_firmware_tuple >= min_req_tuple):
                    continue

        candidates.append(release)

    return candidates


def _newest_release_key(release: Dict) -> Tuple[Tuple[int, ...], str]:
    """Highest firmware version wins; publish time only breaks ties, so a later backport never beats it."""
    kv = extract_key_value_pairs(release.get("body"))
    return _parse_firmware_version(kv.get("release_firmware_version")) or (), release.get("published_at", "")


def _find_release_by_version(
    releases: List[Dict],
    release_prefix: str,
    target_firmware_tuple: Tuple[int, ...],
    *,
    bootloader_sha256: Optional[str] = None,
    device_id: Optional[str] = None,
    audience: Optional[ReleaseAudience] = None,
    client: Optional[AppClient] = None,
    peripheral_id: Optional[str] = None,
) -> Optional[Dict]:
    """Return the release whose release_firmware_version equals the target, or None.

    Reuses _find_candidate_releases (current=None) for the device-prefix / draft / prerelease / tag
    filtering, sorts newest-published first (matching get_stable/get_latest) so the result is
    deterministic if two releases ever advertise the same version, then matches the exact target. An
    unparseable stored version simply won't equal the (already-validated) target, so it is skipped.
    Ignores rollout_percent for support/reverts, except on a secure-link release;
    blocked releases remain unavailable.
    """
    candidates = _find_candidate_releases(
        releases,
        release_prefix,
        device_id=device_id,
        ignore_rollout_percent=True,
        audience=audience,
        bootloader_sha256=bootloader_sha256,
        client=client,
        peripheral_id=peripheral_id,
    )
    candidates.sort(key=lambda r: r.get("published_at", ""), reverse=True)
    for release in candidates:
        kv = extract_key_value_pairs(release.get("body"))
        if _parse_firmware_version(kv.get("release_firmware_version")) == target_firmware_tuple:
            return release
    return None


def _extract_firmware_response(device: DeviceModel, release: Dict) -> Dict:
    """Extract firmware details and download asset from a GitHub release."""
    kv = extract_key_value_pairs(release.get("body"))

    assets = release.get("assets", [])
    asset = None
    if device == DeviceModel.OMI_GLASS:
        for a in assets:
            asset_name = a.get("name")
            if isinstance(asset_name, str) and asset_name.endswith(".bin"):
                asset = a
                break
        if not asset:
            raise HTTPException(status_code=500, detail="No firmware .bin file found in the selected release")
    else:
        for a in assets:
            asset_name = a.get("name")
            if isinstance(asset_name, str) and "ota" in asset_name.lower() and asset_name.endswith(".zip"):
                asset = a
                break
        if not asset:
            raise HTTPException(status_code=500, detail="No OTA zip found in the selected release")

    if not asset.get("browser_download_url"):
        raise HTTPException(status_code=500, detail="Essential release information (download URL) missing")

    ota_steps = kv.get('ota_update_steps', [])
    is_legacy_dfu_str = kv.get('is_legacy_secure_dfu', 'True')
    is_legacy_dfu = str(is_legacy_dfu_str).strip().lower() != 'false'

    return {
        "version": kv.get("release_firmware_version"),
        "min_version": kv.get("minimum_firmware_required"),
        "min_app_version": kv.get("minimum_app_version"),
        "min_app_version_code": kv.get("minimum_app_version_code"),
        "zip_url": asset.get("browser_download_url"),
        "draft": False,
        "ota_update_steps": ota_steps,
        "is_legacy_secure_dfu": is_legacy_dfu,
        "changelog": kv.get("changelog", ""),
    }


def _needs_uid(releases: List[Dict], release_prefix: Optional[str], device_id: Optional[str]) -> bool:
    """Whether any release could use the caller's uid: a uid allowlist, or a partial
    rollout of this device's firmware when the request has no device_id to bucket by."""
    tag_pattern = re.compile(f"^{release_prefix}_v", re.IGNORECASE) if release_prefix else None
    for release in releases:
        kv = extract_key_value_pairs(release.get("body"))
        if AUDIENCE_UIDS_KEY in kv:
            return True
        if _has_device_id(device_id) or tag_pattern is None:
            continue
        if not tag_pattern.match(release.get("tag_name") or ""):
            continue
        percent = _rollout_percent(kv)
        if percent is not None and 0 < percent < 100:
            return True
    return False


async def _request_audience(
    request: Optional[Request],
    releases: List[Dict],
    release_prefix: Optional[str] = None,
    device_id: Optional[str] = None,
) -> ReleaseAudience:
    """The caller's audience. The token is verified only when some release has a uid allowlist,
    or when a partial rollout of this device's firmware must bucket a request without a device_id.

    An absent or invalid token just means no uid: the update check stays anonymous-safe.
    """
    if request is None:
        return ReleaseAudience()
    channel = app_channel(request.headers.get(APP_CHANNEL_HEADER))
    uid_sha256 = None
    if _needs_uid(releases, release_prefix, device_id):
        uid = await run_in_threadpool(_verified_uid, request.headers.get("authorization"), request)
        if uid:
            uid_sha256 = hashlib.sha256(uid.encode("utf-8")).hexdigest()
    return ReleaseAudience(uid_sha256=uid_sha256, channel=channel)


def _verified_uid(authorization: Optional[str], request: Optional[Request] = None) -> Optional[str]:
    parts = (authorization or "").split(" ")
    if len(parts) != 2 or not parts[1]:
        return None
    from utils.other.endpoints import verify_token

    try:
        return verify_token(parts[1], request=request)
    except Exception:  # an unverifiable token only drops the uid allowlist match
        logger.info("firmware audience: token not verified")
        return None


@router.get("/v2/firmware/latest", response_model=FirmwareVersionResponse)
async def get_latest_version(
    device_model: str,
    firmware_revision: str,
    hardware_revision: str,
    manufacturer_name: str,
    device_id: Optional[str] = None,
    request: Request = None,  # pyright: ignore[reportArgumentType]  # FastAPI injects Request; direct callers omit it
    bootloader_sha256: Optional[str] = None,
    peripheral_id: Optional[str] = None,
):
    """Return the newest eligible update using stable device rollout cohorts.

    device_id is the hex SHA-256 of the device's normalized DIS serial, never the
    raw serial. Omit it when no serial is available; partial rollouts then bucket by
    the caller's verified account, and a caller with neither cannot receive them.
    peripheral_id is the hex SHA-256 of the Bluetooth identifier the app connects to;
    it only matches unit allowlists and bench loader measurements, never a rollout
    cohort. Blocked releases are never offered. Releases with an audience
    (allow_uid_sha256, channels) also read the caller's token and app channel.
    """
    device = _get_device_by_model_number(device_model)
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")

    # Refuse to recommend an upgrade when we can't trust the current version.
    # A missing/garbled firmware_revision used to be silently treated as 0.0.0,
    # which made every legacy release look "newer" and surfaced stale upgrade
    # prompts to users whose actual firmware was current. Fail loud instead.
    current_firmware_tuple = _parse_firmware_version(firmware_revision)
    if current_firmware_tuple is None:
        raise HTTPException(
            status_code=400,
            detail="Could not determine current firmware version",
        )

    releases = await get_omi_github_releases("github_releases_omi", tag_filter=FIRMWARE_TAG_PATTERN)
    if not releases:
        raise HTTPException(status_code=404, detail="No releases found for the repository")

    release_prefix = _get_release_prefix(device)
    audience = await _request_audience(request, releases, release_prefix, device_id)
    candidates = _find_candidate_releases(
        releases,
        release_prefix,
        current_firmware_tuple,
        device_id,
        audience=audience,
        bootloader_sha256=bootloader_sha256,
        client=_request_app_client(request),
        peripheral_id=peripheral_id,
    )

    if not candidates:
        raise HTTPException(status_code=404, detail="No suitable firmware update found for your device version.")

    return _extract_firmware_response(device, max(candidates, key=_newest_release_key))


@router.get("/v2/firmware/stable", response_model=FirmwareVersionResponse)
async def get_stable_version(
    device_model: str,
    bootloader_sha256: Optional[str] = None,
    request: Request = None,  # pyright: ignore[reportArgumentType]  # FastAPI injects Request; direct callers omit it
    device_id: Optional[str] = None,
):
    """Return the latest stable firmware for a device, regardless of current version.

    Used for rolling back to the official stable firmware after flashing custom firmware.
    device_id (the hex SHA-256 of the DIS serial) is the unit evidence a released
    secure-link firmware needs here as on the update path.
    """
    device = _get_device_by_model_number(device_model)
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")

    releases = await get_omi_github_releases("github_releases_omi", tag_filter=FIRMWARE_TAG_PATTERN)
    if not releases:
        raise HTTPException(status_code=404, detail="No releases found for the repository")

    release_prefix = _get_release_prefix(device)
    candidates = _find_candidate_releases(
        releases,
        release_prefix,
        device_id=device_id,
        bootloader_sha256=bootloader_sha256,
        client=_request_app_client(request),
        stable=True,
    )

    if not candidates:
        raise HTTPException(status_code=404, detail="No stable firmware found for your device.")

    return _extract_firmware_response(device, max(candidates, key=_newest_release_key))


@router.get("/v2/firmware/version", response_model=FirmwareVersionResponse)
async def get_firmware_version(
    device_model: str,
    version: str,
    bootloader_sha256: Optional[str] = None,
    device_id: Optional[str] = None,
    request: Request = None,  # pyright: ignore[reportArgumentType]  # FastAPI injects Request; direct callers omit it
    peripheral_id: Optional[str] = None,
):
    """Return the OTA metadata for a specific published firmware version of a device.

    Complements /v2/firmware/stable by making any individual published build addressable, e.g. to pin
    or roll a device back to a known-good earlier version, or for QA/support to flash a named build.
    Explicit requests ignore rollout_percent for support/reverts, but blocked releases return 404, and
    a secure-link release keeps its app floors, loader guard, audience and rollout.
    """
    device = _get_device_by_model_number(device_model)
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")

    target = _parse_firmware_version(version)
    if target is None:
        raise HTTPException(status_code=400, detail="Could not parse requested firmware version")

    releases = await get_omi_github_releases("github_releases_omi", tag_filter=FIRMWARE_TAG_PATTERN)
    if not releases:
        raise HTTPException(status_code=404, detail="No releases found for the repository")

    match = _find_release_by_version(
        releases,
        _get_release_prefix(device),
        target,
        bootloader_sha256=bootloader_sha256,
        device_id=device_id,
        audience=await _request_audience(request, releases),
        client=_request_app_client(request),
        peripheral_id=peripheral_id,
    )
    if not match:
        raise HTTPException(status_code=404, detail="Requested firmware version not found for your device.")

    return _extract_firmware_response(device, match)
