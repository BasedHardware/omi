"""Canonical bytes for the batch-decision/v1 wire format."""

from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_EVEN
import hashlib
import hmac
import json
import math


def seconds(value) -> str:
    number = Decimal(str(value)).quantize(Decimal('0.001'), rounding=ROUND_HALF_EVEN)
    if not number.is_finite():
        raise ValueError('duration must be finite')
    return format(number.copy_abs() if number == 0 else number, 'f')


def _number(value: float) -> str:
    if not math.isfinite(value):
        raise ValueError('JCS requires finite numbers')
    if value == 0:
        return '0'
    shortest = Decimal(repr(value))
    if 1e-6 <= abs(value) < 1e21:
        return format(shortest, 'f').removesuffix('.0')
    mantissa, exponent = format(shortest.normalize(), 'e').split('e')
    return f'{mantissa}e{int(exponent):+d}'


def _encode(value) -> str:
    if value is None or isinstance(value, (bool, str)):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, int):
        # JCS numbers have IEEE 754 semantics. Use strings for larger exact IDs.
        if int(float(value)) != value:
            raise ValueError('integer is not exactly representable in JCS')
        return str(value) if abs(value) < 10**21 else _number(float(value))
    if isinstance(value, float):
        return _number(value)
    if isinstance(value, (tuple, list)):
        return '[' + ','.join(map(_encode, value)) + ']'
    if isinstance(value, dict):
        keys = sorted(value, key=lambda key: key.encode('utf-16-be'))
        return '{' + ','.join(_encode(key) + ':' + _encode(value[key]) for key in keys) + '}'
    raise TypeError(f'unsupported JCS type: {type(value).__name__}')


def canonical(value) -> bytes:
    return _encode(value).encode('utf-8')


def owner_digest_key(secret: bytes, owner: str) -> bytes:
    prk = hmac.digest(owner.encode(), secret, 'sha256')
    return hmac.digest(prk, b'omi-batch-shadow-digest-v1\x01', 'sha256')


def transcript_digest(secret: bytes, owner: str, segments: list[dict]) -> str:
    normalized = [
        {
            'text': segment['text'],
            'start': seconds(segment['start']),
            'end': seconds(segment['end']),
            'speaker': segment.get('speaker') or 'SPEAKER_00',
            'is_user': bool(segment.get('is_user', False)),
        }
        for segment in segments
    ]
    return hmac.new(owner_digest_key(secret, owner), canonical(normalized), hashlib.sha256).hexdigest()


def instant(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat().replace('+00:00', 'Z')
