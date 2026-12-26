"""Server request clocks and bounded upload metadata without storage IO."""

from contextvars import ContextVar
import math

started_at: ContextVar[float | None] = ContextVar('omi_request_started_at', default=None)

CLASSES = frozenset({'paid', 'trial', 'free', 'unknown'})
HOLD_STATES = frozenset({'none', 'bg300', 'fg_preview300', 'fg60', 'unknown'})
MAX_UPLOAD_AGE_MS = 86_400_000


def bounded_class(value):
    return value if isinstance(value, str) and value in CLASSES else 'unknown'


def bounded_hold_state(value):
    return value if isinstance(value, str) and value in HOLD_STATES else 'unknown'


def silence_fields(names, values):
    # Identify mobile admission independently of the optional header. Missing,
    # repeated and malformed answers must not enter the control denominator.
    if not any(name.startswith('audio_omimobilebatch') for name in names):
        return {}
    arm = values[0] if isinstance(values, list) and len(values) == 1 else None
    return {'silence_arm': arm if arm in ('control', 'treatment') else 'unknown'}


def recovered_label(value):
    return 'true' if value is True else 'false'


def bounded_app_platform(value):
    return 'ios' if value == 'ios' else 'unknown'


def parse_upload_age_ms(value, *, maximum=MAX_UPLOAD_AGE_MS):
    if not isinstance(value, str) or not value.isascii() or not value.isdecimal():
        return None
    # Bound conversion even for clients that send extra leading zeroes.
    digits = value.lstrip('0')
    if len(digits) > len(str(maximum)):
        return None
    age = int(digits or '0')
    return age if age <= maximum else None


def clock_fields(arrived_at, entitlement):
    if type(arrived_at) not in (int, float) or not math.isfinite(arrived_at) or arrived_at < 0:
        return {}
    return {'upload_arrived_at': arrived_at, 'upload_entitlement': bounded_class(entitlement)}


def context_fields(context):
    context = context or {}
    fields = clock_fields(context.get('upload_arrived_at'), context.get('upload_entitlement'))
    if 'silence_arm' in context:
        arm = context['silence_arm']
        fields['silence_arm'] = arm if arm in ('control', 'treatment') else 'unknown'
    if 'upload_hold_state' in context:
        fields['upload_hold_state'] = bounded_hold_state(context['upload_hold_state'])
    if context.get('upload_recovered') is True:
        fields['upload_recovered'] = True
    if bounded_app_platform(context.get('upload_app_platform')) == 'ios':
        fields['upload_app_platform'] = 'ios'
        age = context.get('upload_wal_seal_age_ms')
        if (
            type(age) is int
            and 0 <= age <= MAX_UPLOAD_AGE_MS
            and fields.get('upload_hold_state', 'unknown') != 'unknown'
        ):
            fields['upload_wal_seal_age_ms'] = age
    fresh_journal_age = context.get('upload_fresh_journal_seal_age_ms')
    if type(fresh_journal_age) is int and 0 <= fresh_journal_age <= MAX_UPLOAD_AGE_MS:
        fields['upload_fresh_journal_seal_age_ms'] = fresh_journal_age
    return fields
