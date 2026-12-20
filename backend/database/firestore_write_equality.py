"""Compare prepared field values using Firestore's literal encoding."""

try:
    from google.cloud.firestore_v1._helpers import encode_value
    from google.cloud.firestore_v1.types import Value
except ImportError:  # Isolated entry points can run with a file-less Firestore stub.
    encode_value = None
    Value = None


def encoding_available() -> bool:
    return encode_value is not None and Value is not None


def same_value(left, right) -> bool:
    if encode_value is None or Value is None:
        raise TypeError('Firestore literal encoder is unavailable')
    return Value.pb(encode_value(left)).SerializeToString(deterministic=True) == Value.pb(
        encode_value(right)
    ).SerializeToString(deterministic=True)


def same_patch(stored: dict, patch: dict, *, compare=same_value) -> bool:
    # Dotted and quoted paths, transforms, and absent fields need the write
    # path to interpret them. Compare only literal values on plain keys.
    return all(
        '.' not in key and '`' not in key and key in stored and compare(stored[key], value)
        for key, value in patch.items()
    )
