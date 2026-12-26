"""Ship-on protection for speech-bearing empty ASR. Read the kill switch per call."""

import hashlib
import os
import re

PARKED_EMPTY_ASR_RECOVERY_ENABLED_ENV = 'BATCH_PIPELINE_PARKED_EMPTY_ASR_RECOVERY_ENABLED'
PARKED_EMPTY_ASR_RECOVERY_OWNERS_ENV = 'BATCH_PIPELINE_PARKED_EMPTY_ASR_RECOVERY_OWNERS'
PARKED_EMPTY_ASR_RECOVERY_UNITS_ENV = 'BATCH_PIPELINE_PARKED_EMPTY_ASR_RECOVERY_UNITS'
PARKED_EMPTY_ASR_RECOVERY_MAX_PER_HOUR_ENV = 'BATCH_PIPELINE_PARKED_EMPTY_ASR_RECOVERY_MAX_PER_HOUR'
ALL_OWNERS = '*'
DEFAULT_PARKED_EMPTY_ASR_MAX_PER_HOUR = 200
MAX_PARKED_EMPTY_ASR_MAX_PER_HOUR = 2000
# With this much measured speech and no words the phone keeps its own copy of the recording. Vendor recovery may
# tune its own floor independently.
PHONE_KEEPS_SPEECH_SECONDS = 2.0
_OWNER_TAG_RE = re.compile(r'^[0-9a-f]{12}$')


def parked_empty_asr_owner_tag(owner_id: str) -> str:
    """Short sha256(uid)[:12] tag used in env config so raw UIDs never appear in config or Git."""
    return hashlib.sha256(owner_id.encode()).hexdigest()[:12]


def _listed(raw: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(value.strip() for value in raw.split(',') if value.strip()))


def _parsed_owner_tags(raw: str) -> tuple[str, ...]:
    tags = []
    for token in _listed(raw):
        normalized = token.lower()
        if normalized == ALL_OWNERS:
            return (ALL_OWNERS,)
        if _OWNER_TAG_RE.fullmatch(normalized):
            tags.append(normalized)
    return tuple(dict.fromkeys(tags))


def parked_empty_asr_max_per_hour() -> int:
    """Bounded hourly unpark cap for parked empty_asr units (default 200, clamped 1..2000, 0 disables).

    Blank/unset keeps the default 200; explicit '0', negative, or malformed values fail closed to 0.
    """
    raw = os.getenv(PARKED_EMPTY_ASR_RECOVERY_MAX_PER_HOUR_ENV, '').strip()
    if not raw:
        return DEFAULT_PARKED_EMPTY_ASR_MAX_PER_HOUR
    try:
        value = int(raw)
    except ValueError:
        return 0
    if value <= 0:
        return 0
    return min(value, MAX_PARKED_EMPTY_ASR_MAX_PER_HOUR)


def parked_empty_asr_recovery_scope() -> tuple[tuple[str, ...], tuple[str, ...]] | None:
    """(owner tags, unit ids) for parked non-language empty_asr recovery, or None while off (#28410).

    Default off. Requires ENABLED='true', positive MAX_PER_HOUR, and at least one valid owner tag
    (sha256(uid)[:12] or '*') or unit id. Read per sweep pass.
    """
    if os.getenv(PARKED_EMPTY_ASR_RECOVERY_ENABLED_ENV, 'false').strip().lower() != 'true':
        return None
    if parked_empty_asr_max_per_hour() <= 0:
        return None
    owners = _parsed_owner_tags(os.getenv(PARKED_EMPTY_ASR_RECOVERY_OWNERS_ENV, ''))
    units = _listed(os.getenv(PARKED_EMPTY_ASR_RECOVERY_UNITS_ENV, ''))
    return (owners, units) if owners or units else None


def safety_net_enabled() -> bool:
    return os.getenv('BATCH_PIPELINE_EMPTY_ASR_SAFETY_NET_ENABLED', 'true').strip().lower() != 'false'


def two_recognizer_empty_close_enabled() -> bool:
    return os.getenv('BATCH_PIPELINE_TWO_RECOGNIZER_EMPTY_CLOSE_ENABLED', 'false').strip().lower() == 'true'


def language_guarded_empty_close_enabled() -> bool:
    return os.getenv('BATCH_PIPELINE_LANGUAGE_GUARDED_EMPTY_CLOSE_ENABLED', 'false').strip().lower() == 'true'


def two_empty_recognizers(receipts) -> bool:
    """Two distinct recognizers that each returned a validated empty answer."""
    return (
        isinstance(receipts, dict)
        and len(receipts) == 2
        and all(
            isinstance(receipt, dict)
            and receipt.get('provider') == provider
            and receipt.get('outcome') == 'empty'
            and type(receipt.get('word_count')) is int
            and receipt['word_count'] == 0
            for provider, receipt in receipts.items()
        )
    )


def terminal_empty_allowed(spans, *, recognizer_receipts=None, language_guarded=False) -> bool:
    # A recognizer returning blanks cannot establish that VAD-positive audio is
    # disposable, including sub-second speech. Strict-VAD silence is separate.
    # Two independent recognizers that both return a validated empty answer may,
    # behind their own switch: no automatic step follows that hold, so retaining
    # it only keeps the whole upload unfinished on the phone until it expires.
    # A language-guarded unit never reached Parakeet, so it has its own switch.
    close_enabled = language_guarded_empty_close_enabled if language_guarded else two_recognizer_empty_close_enabled
    return not safety_net_enabled() or not spans or (close_enabled() and two_empty_recognizers(recognizer_receipts))
