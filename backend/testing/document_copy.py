"""Copy a stored document, for the in-memory stores that hand out and take in copies on every call.

``copy.deepcopy`` tracks shared references, which a stored document does not have. Skipping that makes the
copy several times cheaper. Anything that is not plain data (a sentinel, a dict subclass) still goes through
``copy.deepcopy``.
"""

from copy import deepcopy
from datetime import datetime
from typing import Any

_IMMUTABLE = frozenset({str, int, float, bool, bytes, type(None), datetime})


def copy_document(value: Any) -> Any:
    kind = type(value)
    if kind in _IMMUTABLE:
        return value
    if kind is dict:
        return {
            (key if type(key) in _IMMUTABLE else copy_document(key)): (
                item if type(item) in _IMMUTABLE else copy_document(item)
            )
            for key, item in value.items()
        }
    if kind is list:
        return [item if type(item) in _IMMUTABLE else copy_document(item) for item in value]
    if kind is tuple:
        return tuple([copy_document(item) for item in value])
    return deepcopy(value)
