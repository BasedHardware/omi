"""Edge-case request validation helpers (multipart form-JSON, calendar dates,
sync filenames, image chunks, and reusable Query parameter aliases).

Body validation convention: JSON request bodies are validated by FastAPI's
native mechanism — declare the body param as a Pydantic model
(``data: YourRequestModel``) and FastAPI + Pydantic handle parsing, type
checking, and 422-on-malformed. Do NOT hand-parse with ``data: dict`` +
``data.get()`` + manual HTTPException; that pattern is being phased out (see
Phase 1.2 of the schema SSOT plan). This module does NOT centralize body
validation — it only holds helpers for the cases FastAPI's native mechanism
does not cover (multipart/form-data JSON-string fields, multi-field calendar
date validation, filename timestamp parsing, chunked-upload envelopes).
"""

from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any, TypeVar, cast
from urllib.parse import urlsplit

from fastapi import HTTPException, Query
from pydantic import BaseModel, Field, TypeAdapter, ValidationError, model_validator

from utils.sync.capture_clock import CaptureTimeWindowError, capture_time_rejection

PositiveLimit = Annotated[int, Query(ge=1, le=1000)]
CalendarMeetingsLimit = Annotated[int, Query(ge=1, le=100)]
NonNegativeOffset = Annotated[int, Query(ge=0)]
HistoryDays = Annotated[int, Query(ge=1, le=365)]

ModelT = TypeVar('ModelT', bound=BaseModel)


def parse_form_json(
    model_type: type[ModelT] | type[dict[str, Any]], raw_value: str, field_name: str
) -> ModelT | dict[str, Any]:
    """Validate a JSON string submitted in a multipart/form-data field.

    FastAPI cannot apply normal JSON body validation to string form fields. Keep
    this helper as the single boundary for those endpoints so malformed JSON and
    non-object payloads consistently fail with 422 before any I/O work.
    """
    try:
        if issubclass(model_type, BaseModel):
            return model_type.model_validate_json(raw_value)
        return TypeAdapter(dict[str, Any]).validate_json(raw_value)
    except (ValidationError, ValueError) as e:
        raise HTTPException(status_code=422, detail=f'Invalid {field_name}: malformed JSON or validation failed') from e


def normalize_required_webhook_url(external_integration: dict[str, Any]) -> None:
    webhook_url = external_integration.get('webhook_url')
    if not isinstance(webhook_url, str) or not webhook_url.strip():
        raise HTTPException(status_code=422, detail='external_integration.webhook_url is required')
    external_integration['webhook_url'] = webhook_url.strip()


def is_web_url(url: Any) -> bool:
    """Whether a stored link is a full http(s) address."""
    try:
        parts = urlsplit(url or '')
        # Reading a port that is not a number raises ValueError.
        return parts.scheme in ('http', 'https') and bool(parts.hostname) and parts.port != 0
    except (ValueError, TypeError, AttributeError):
        return False


def require_web_app_links(external_integration: dict[str, Any]) -> None:
    """People open an app's home and setup links from Omi, so another kind of link is refused.

    An address without `https://` is left as it was: it opens nothing, and old apps have some.
    """
    steps = external_integration.get('auth_steps')
    links = [external_integration.get('app_home_url')]
    links += [
        cast(dict[str, Any], step).get('url')
        for step in (steps if isinstance(steps, list) else [])
        if isinstance(step, dict)
    ]
    for link in links:
        if isinstance(link, str) and ':' in link.split('/', 1)[0] and not is_web_url(link):
            raise HTTPException(status_code=422, detail='App links must start with https:// or http://')


def backfill_app_home_url_from_auth_steps(external_integration: dict[str, Any]) -> None:
    """Runs on every create and edit, so it is also where the links are checked."""
    require_web_app_links(external_integration)
    if external_integration.get('app_home_url'):
        return
    auth_steps = external_integration.get('auth_steps')
    if not auth_steps:
        return
    if not isinstance(auth_steps, list):
        raise HTTPException(status_code=422, detail='external_integration.auth_steps must be a list')
    auth_steps_list: list[Any] = cast(list[Any], auth_steps)
    if len(auth_steps_list) != 1:
        return
    auth_step = auth_steps_list[0]
    if not isinstance(auth_step, dict):
        raise HTTPException(status_code=422, detail='external_integration.auth_steps[0].url is required')
    step_dict: dict[str, Any] = cast(dict[str, Any], auth_step)
    if not step_dict.get('url'):
        raise HTTPException(status_code=422, detail='external_integration.auth_steps[0].url is required')
    external_integration['app_home_url'] = step_dict['url']


def validate_calendar_date(value: str | None, field_name: str = 'date') -> str | None:
    """Validate YYYY-MM-DD strings as real calendar dates and return the original string."""
    if value is None:
        return None
    try:
        date.fromisoformat(value)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=f'Invalid {field_name}: expected a real YYYY-MM-DD date') from e
    return value


def parse_timezone_aware_datetime(value: str, field_name: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError as e:
        raise ValueError(f'{field_name} must be a valid ISO 8601 datetime') from e
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f'{field_name} must include a timezone offset')
    return parsed


MAX_IMAGE_CHUNK_TOTAL = 4096
# 10000-01-01 UTC, the first instant beyond datetime's range, in the finest accepted unit.
_SYNC_TIMESTAMP_MS_LIMIT = 253_402_300_800_000


def parse_sync_filename_timestamp(path: str, *, enforce_window: bool = True) -> int | float:
    """Parse and validate the unix timestamp in a sync upload/segment filename.

    Upload filenames are expected to end with _<unix-seconds-or-millis>.bin;
    VAD segment files are named <unix-seconds-or-millis>.wav. The returned
    timestamp is UTC seconds and is safe to pass to fromtimestamp(...,
    tz=timezone.utc). Capture times may sit ahead of the server clock within
    the shared future-skew tolerance (utils.sync.capture_clock); beyond it or
    malformed values are rejected. Pre-2024 values keep their raw identity;
    storage normalizes them to receipt time unless the early-clamp switch is off.

    ``enforce_window=False`` skips the plausibility window for internal
    WAL/VAD clock reads: segment names are derived as source capture time plus
    a speech offset, so a name derived from an admitted near-tolerance source
    can legitimately sit past the window. Admission boundaries (staging) keep
    the default and own the window check.
    """
    filename = path.split('/')[-1]
    timestamp_part = filename.rsplit('_', 1)[1] if '_' in filename else filename
    raw_timestamp_text = timestamp_part.rsplit('.', 1)[0]
    try:
        raw_timestamp = Decimal(raw_timestamp_text)
    except InvalidOperation as e:
        raise ValueError('invalid timestamp') from e
    # Bound the Decimal before scaling or expanding exponent notation into an integer.
    if not raw_timestamp.is_finite() or not 0 < raw_timestamp < _SYNC_TIMESTAMP_MS_LIMIT:
        raise ValueError('invalid timestamp')

    timestamp_decimal = raw_timestamp / Decimal(1000) if raw_timestamp > Decimal(10_000_000_000) else raw_timestamp
    if timestamp_decimal == timestamp_decimal.to_integral_value():
        timestamp = int(timestamp_decimal)
    else:
        timestamp = float(timestamp_decimal)
    try:
        timestamp_dt = datetime.fromtimestamp(timestamp, tz=timezone.utc)
    except (OSError, OverflowError, ValueError) as e:
        raise ValueError('invalid timestamp') from e

    if enforce_window:
        rejection = capture_time_rejection(timestamp_dt)
        if rejection is not None:
            raise CaptureTimeWindowError(rejection)
    return timestamp


class ImageChunkEnvelope(BaseModel):
    id: str = Field(min_length=1)
    index: int = Field(ge=0)
    total: int = Field(ge=1, le=MAX_IMAGE_CHUNK_TOTAL)
    data: str = Field(min_length=1)

    @model_validator(mode='after')
    def validate_index_within_total(self):
        if self.index >= self.total:
            raise ValueError('index must be smaller than total')
        return self

    def validate_against_cached_total(self, cached_total: int | None) -> None:
        if cached_total is not None and cached_total != self.total:
            raise ValueError('total must be consistent for all chunks in an image upload')
