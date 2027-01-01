from typing import Any


class InvalidIdError(ValueError):
    """An identifier failed clean_id validation: a client-input mistake.

    Subclasses ValueError so existing callers that catch ValueError keep
    working, while routes can catch only this type and let every other
    ValueError (Firestore, schedule writes) surface as a retryable 500.
    """


def clean_id(val: Any, field_name: str = "Identifier") -> str:
    """Sanitize identifier against path traversal, null bytes, empty strings, and length overruns."""
    if not isinstance(val, str):
        raise InvalidIdError(f"{field_name} must be a string")
    cleaned = val.strip()
    if not cleaned:
        raise InvalidIdError(f"{field_name} cannot be empty")
    if len(cleaned) > 256:
        raise InvalidIdError(f"{field_name} exceeds maximum allowable length of 256 characters")
    if '/' in cleaned or '\\' in cleaned or '\x00' in cleaned:
        raise InvalidIdError(f"{field_name} contains prohibited path-traversal or control characters")
    return cleaned
