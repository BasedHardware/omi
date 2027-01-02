"""HTTP client for the Omi developer API.

This is the single surface every command goes through. It owns:

* Bearer-token injection from the active :class:`omi_cli.config.Profile`.
* Retry/backoff for rate limits and safe-to-replay failures, honoring
  ``Retry-After`` when the server provides one.
* Translating non-2xx responses into the :mod:`omi_cli.errors` hierarchy so the
  call sites just see a clean exception.
* Sniffing the rate-limit policy from the response body so the user gets a
  useful message instead of a bare ``429``.

The client is sync (httpx ``Client``, not ``AsyncClient``) — Typer commands run
synchronously and the I/O is one request at a time. The complexity of an event
loop here would buy nothing.
"""

from __future__ import annotations

import json
import math
import re
import urllib.parse
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Iterator, Mapping, Optional

import httpx
from tenacity import (
    RetryCallState,
    Retrying,
    retry_if_exception,
    wait_exponential_jitter,
)

from omi_cli import __version__
from omi_cli.config import Profile
from omi_cli.errors import CliError, NotFoundError, RateLimitError, ServerError, TransportError, UsageError, from_status

USER_AGENT = f"omi-cli/{__version__} (+https://github.com/BasedHardware/omi)"
DEFAULT_TIMEOUT = httpx.Timeout(30.0, connect=10.0)
CHAT_STREAM_TIMEOUT = httpx.Timeout(120.0, connect=10.0)
# Tries for one request, or for all the pages of one list or lookup together (see _RetryBudget).
MAX_RETRY_ATTEMPTS = 4
# Reads one ``list`` command may use to continue pages the server cut short.
MAX_LIST_READS = 5
# Maximum server-supplied Retry-After the CLI will wait before retrying. When
# the hint exceeds this, automatic retries stop and the caller gets the mapped
# CliError immediately instead of sleeping a truncated delay and retrying early.
MAX_RETRY_AFTER_SECONDS = 60.0

# Dev-API rate-limit policies surfaced to users on 429, as the
# ``(max_requests, window_seconds)`` pairs the backend declares in
# ``RATE_POLICIES`` (``backend/utils/rate_limit_config.py``). Mirroring the
# backend's own units keeps per-minute budgets expressible; writing the label
# out by hand could only ever say "/hr". A policy absent here is reported by
# name alone rather than given an invented budget.
KNOWN_RATE_LIMIT_POLICIES: dict[str, tuple[int, int]] = {
    "dev:key_read": (120, 3600),
    "dev:memories_read": (120, 3600),
    "dev:action_items_read": (120, 3600),
    "dev:conversation_reads_total": (60, 3600),
    "dev:conversations_read": (60, 3600),
    "dev:conversation_detail_read": (60, 3600),
    "dev:conversation_transcript_read": (25, 3600),
    "dev:goals_read": (120, 3600),
    "dev:conversations": (25, 3600),
    "dev:conversations_from_segments": (30, 3600),
    "dev:ask": (25, 3600),
    "dev:memories": (120, 3600),
    "dev:memories_write_burst": (30, 60),
    "dev:memories_batch": (15, 3600),
    "dev:action_items_write": (120, 3600),
    "dev:goals_write": (120, 3600),
}

# Window lengths the backend actually uses, in the units a person reads.
_RATE_LIMIT_WINDOW_LABELS = {60: "min", 3600: "hr", 86400: "day"}


class OmiClient:
    """Thin wrapper around :class:`httpx.Client`. One per CLI invocation."""

    def __init__(self, profile: Profile, *, timeout: Optional[httpx.Timeout] = None, verbose: bool = False) -> None:
        # Pre-flight: if this is an OAuth profile and the cached Firebase ID
        # token is expired (or close to it), refresh before we build the bearer
        # header so the very first request goes out with a fresh token.
        # ``omi_cli.auth.oauth`` is imported lazily because it pulls in
        # ``http.server`` / ``socketserver`` which we don't need for the more
        # common API-key path.
        if profile.auth_method == "oauth":
            from omi_cli.auth import oauth as oauth_auth  # local to avoid import cost on api_key path

            if oauth_auth.needs_refresh(profile):
                new_id_token = oauth_auth.refresh_id_token(profile.name)
                # Mutate the in-memory profile so _build_headers picks up the
                # new token without re-reading the config file.
                profile.id_token = new_id_token

        self._profile = profile
        self._verbose = verbose
        self._http = httpx.Client(
            base_url=profile.api_base.rstrip("/"),
            headers=self._build_headers(profile),
            timeout=timeout or DEFAULT_TIMEOUT,
            follow_redirects=False,
        )

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "OmiClient":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    # ------------------------------------------------------------------
    # Verb shims
    # ------------------------------------------------------------------

    def get(self, path: str, *, params: Optional[Mapping[str, Any]] = None) -> Any:
        return self._request("GET", path, params=params)

    def list_rows(self, path: str, params: Mapping[str, Any]) -> tuple[Any, Optional[CliError]]:
        """Read one list, continuing pages the server cut short from the server's own position.

        Returns the rows and, when they are only the first part of what was asked for, the error
        to raise once they are printed. Without a single row the error is raised here.
        """
        query, limit = dict(params), params["limit"]
        rows: list[Any] = []
        unfinished: CliError = ServerError(
            message="The Omi API could not finish this read; results are incomplete. Retry, or ask for a smaller range."
        )
        retries = _RetryBudget()
        for _ in range(MAX_LIST_READS):
            try:
                page, headers = self._request("GET", path, params=query, with_headers=True, retries=retries)
            except CliError as exc:
                if not rows:
                    raise
                message = f"{exc.message}; results are incomplete"
                unfinished = CliError(message, exc.exit_code, detail=exc.detail, extra=exc.extra)
                break
            truncated = headers.get("X-Omi-List-Truncated", "").strip().lower() == "true"
            if not isinstance(page, list):
                return page, unfinished if truncated else None
            rows += page
            if not truncated or len(rows) >= limit:
                return rows, None
            cursor, resume = headers.get("X-Omi-Next-Cursor"), headers.get("X-Omi-Next-Offset", "")
            if not page:
                break
            if cursor:
                query.update(cursor=cursor, offset=0)
            elif "cursor" not in query and resume.isdecimal() and len(resume) <= 5 and int(resume) > query["offset"]:
                query["offset"] = int(resume)
            else:
                break
            query["limit"] = limit - len(rows)
        if not rows:
            raise unfinished
        return rows, unfinished

    def list_all_rows(
        self,
        path: str,
        *,
        params: Optional[Mapping[str, Any]] = None,
        page_size: int = 100,
        max_offset_limit: int = 5000,
        max_pages: int = 50,
    ) -> tuple[list[Any], Optional[CliError]]:
        """Fetch pages sequentially up to ``max_offset_limit`` (offset + limit ceiling).

        Mirrors ``find_by_id``'s handling of ``X-Omi-List-Truncated``, ``X-Omi-Has-More``,
        and ``X-Omi-Next-Offset`` headers. Returns ``(rows, unfinished)`` when at least
        one row was collected; raises ``unfinished`` directly when no rows were returned.
        """
        if page_size <= 0 or max_offset_limit <= 0 or max_pages <= 0:
            raise ValueError("page_size, max_offset_limit, and max_pages must be positive")

        rows: list[Any] = []
        offset = 0
        retries = _RetryBudget()
        unfinished: Optional[CliError] = None
        pages_read = 0

        while offset < max_offset_limit:
            if pages_read >= max_pages:
                unfinished = ServerError(
                    message=(
                        f"Export incomplete ({len(rows)} items exported): " f"reached the maximum of {max_pages} pages."
                    )
                )
                break
            limit = min(page_size, max_offset_limit - offset)
            query = dict(params or {})
            query["limit"] = limit
            query["offset"] = offset
            try:
                page, headers = self._request("GET", path, params=query, with_headers=True, retries=retries)
            except CliError as exc:
                if not rows:
                    raise
                unfinished = CliError(
                    f"{exc.message}; export is incomplete ({len(rows)} items collected)",
                    exc.exit_code,
                    detail=exc.detail,
                    extra=exc.extra,
                )
                break

            pages_read += 1
            if not isinstance(page, list):
                unfinished = ServerError(
                    message=(
                        f"Unexpected non-list response while exporting; "
                        f"export is incomplete ({len(rows)} items collected)."
                    )
                )
                break

            rows.extend(page)
            truncated = headers.get("X-Omi-List-Truncated", "").strip().lower() == "true"
            more = headers.get("X-Omi-Has-More", "").strip().lower()
            raw_resume = headers.get("X-Omi-Next-Offset")
            resume = raw_resume.strip() if raw_resume is not None else ""
            has_resume = bool(resume)

            if truncated or more == "true" or has_resume:
                if offset + limit >= max_offset_limit:
                    unfinished = ServerError(
                        message=(
                            f"Export incomplete ({len(rows)} items exported): "
                            f"reached the API limit of {max_offset_limit} (offset + limit)."
                        )
                    )
                    break
                if (
                    not resume
                    or not resume.isascii()
                    or not resume.isdecimal()
                    or len(resume) > max(5, len(str(max_offset_limit)))
                ):
                    unfinished = ServerError(
                        message=(
                            f"Export incomplete ({len(rows)} items exported): "
                            "server truncated the list without a valid resume offset."
                        )
                    )
                    break
                next_offset = int(resume)
                if not offset < next_offset <= offset + limit:
                    unfinished = ServerError(
                        message=(
                            f"Export incomplete ({len(rows)} items exported): "
                            f"server returned an out-of-range resume offset ({next_offset})."
                        )
                    )
                    break
                if next_offset >= max_offset_limit:
                    unfinished = ServerError(
                        message=(
                            f"Export incomplete ({len(rows)} items exported): "
                            f"reached the API limit of {max_offset_limit} (offset + limit)."
                        )
                    )
                    break
                offset = next_offset
            elif not page:
                break
            else:
                next_offset = offset + limit
                if next_offset >= max_offset_limit:
                    if more == "false" and len(page) < limit:
                        break
                    unfinished = ServerError(
                        message=(
                            f"Export incomplete ({len(rows)} items exported): "
                            f"reached the API limit of {max_offset_limit} (offset + limit)."
                        )
                    )
                    break
                offset = next_offset

        if not rows and unfinished is not None:
            raise unfinished
        return rows, unfinished

    def find_by_id(self, path: str, item_id: str, label: str, *, page_size: int, max_pages: int) -> dict[str, Any]:
        """Scan developer lists without treating a budget stop as proof of absence."""
        offset = 0
        retries = _RetryBudget()
        for _ in range(max_pages):
            page, headers = self._request(
                "GET", path, params={"limit": page_size, "offset": offset}, with_headers=True, retries=retries
            )
            if isinstance(page, list):
                for item in page:
                    if isinstance(item, dict) and item.get("id") == item_id:
                        return item

            truncated = headers.get("X-Omi-List-Truncated", "").strip().lower() == "true"
            more = headers.get("X-Omi-Has-More", "").strip().lower()
            resume = headers.get("X-Omi-Next-Offset")
            if truncated or more == "true" or resume is not None:
                # Memories can resume a partial read. Action items currently
                # supply only truncation, so guessing a stride could skip rows.
                if resume is None or not resume.isdecimal() or len(resume) > 5:
                    break
                next_offset = int(resume)
                if not offset < next_offset <= offset + page_size:
                    break
                offset = next_offset
            elif not page or not isinstance(page, list):
                raise NotFoundError(message=f"{label} not found: {item_id}")
            else:
                # Filtering after paging can leave a nonempty page with Has-More: false.
                offset += page_size

        raise ServerError(message=f"{label} lookup incomplete. Retry later.")

    def post(self, path: str, *, json_body: Optional[Mapping[str, Any]] = None) -> Any:
        return self._request("POST", path, json_body=json_body)

    def patch(
        self,
        path: str,
        *,
        json_body: Optional[Mapping[str, Any]] = None,
        params: Optional[Mapping[str, Any]] = None,
    ) -> Any:
        return self._request("PATCH", path, json_body=json_body, params=params)

    def delete(self, path: str) -> Any:
        return self._request("DELETE", path)

    def stream_post_lines(
        self,
        path: str,
        *,
        json_body: Mapping[str, Any],
        headers: Optional[Mapping[str, str]] = None,
    ) -> Iterator[str]:
        """Stream one POST response without replaying a possibly accepted chat turn.

        Unlike ordinary reads, retrying after a stream disconnect could send the
        user's message twice. The caller owns parsing the application protocol.
        """
        try:
            with self._http.stream(
                "POST", path, json=json_body, headers=headers, timeout=CHAT_STREAM_TIMEOUT
            ) as response:
                if self._verbose:
                    import sys

                    sys.stderr.write(f"[debug] POST {path} → {response.status_code} (stream)\n")
                if not 200 <= response.status_code < 300:
                    response.read()
                    raise self._error_from_response(response)
                yield from response.iter_lines()
        except (httpx.TransportError, httpx.DecodingError) as exc:
            raise TransportError(
                message="Chat connection interrupted",
                detail="The message may have reached Omi. Check `omi chat --history` before sending it again.",
            ) from exc

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[Mapping[str, Any]] = None,
        json_body: Optional[Mapping[str, Any]] = None,
        with_headers: bool = False,
        retries: Optional[_RetryBudget] = None,
    ) -> Any:
        """Return the parsed body and, for list scans, the matching response headers.

        Pass one ``retries`` to every page of a list so that an outage is not retried per page.
        """
        # Filter ``None`` out of params so callers can pass optional fields
        # without sentinel checks.
        cleaned_params = {k: v for k, v in (params or {}).items() if v is not None} or None

        retrying = Retrying(
            reraise=True,
            stop=retries or _RetryBudget(),
            # Honor server-supplied Retry-After when present, otherwise fall
            # back to exponential jitter. See ``_retry_wait`` for the logic.
            wait=_retry_wait,
            retry=retry_if_exception(lambda exc: _may_retry(method, exc)),
        )

        try:
            for attempt in retrying:
                with attempt:
                    response = self._http.request(
                        method, path, params=cleaned_params, json=json_body, headers=self._bearer_headers_for(path)
                    )
                    self._maybe_log(method, path, response)
                    if response.status_code >= 500:
                        retry_after = _parse_retry_after(response.headers.get("Retry-After"))
                        if _retry_after_exceeds_automatic_wait(retry_after):
                            if method in _AMBIGUOUS_WRITE_METHODS:
                                raise _unknown_write_outcome(method, response=response)
                            raise self._error_from_response(response)
                        raise _RetryableHttp(response, retry_after=retry_after)
                    if response.status_code == 429:
                        retry_after = _parse_retry_after(response.headers.get("Retry-After"))
                        if _retry_after_exceeds_automatic_wait(retry_after):
                            raise self._error_from_response(response)
                        # Surface the structured RateLimitError so callers can show
                        # a useful message; tenacity treats this as retryable.
                        raise _RetryableHttp(response, retry_after=retry_after)
                    body = self._handle_response(response)
                    return (body, response.headers) if with_headers else body
        except _RetryableHttp as exc:
            if method in _AMBIGUOUS_WRITE_METHODS and exc.response.status_code >= 500:
                raise _unknown_write_outcome(method, response=exc.response) from exc
            # We exhausted retries — convert to the proper CliError now.
            raise self._error_from_response(exc.response)
        except httpx.TransportError as exc:
            if method in _AMBIGUOUS_WRITE_METHODS and not isinstance(
                exc, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)
            ):
                raise _unknown_write_outcome(method) from exc
            if method in _AMBIGUOUS_WRITE_METHODS:
                raise TransportError(
                    message="Connection failed",
                    detail=f"{type(exc).__name__} after {MAX_RETRY_ATTEMPTS} attempts. Check your connection and retry.",
                ) from exc
            raise TransportError(
                message="Connection failed",
                detail="Unable to reach the Omi API. Check your network connection or try again shortly.",
            ) from exc
        # Unreachable — Retrying always either returns or raises — but the type
        # checker doesn't know that.
        raise RuntimeError("unreachable")

    def _handle_response(self, response: httpx.Response) -> Any:
        if 200 <= response.status_code < 300:
            if response.status_code == 204 or not response.content:
                return None
            return _safe_parse_json(response)
        raise self._error_from_response(response)

    def _error_from_response(self, response: httpx.Response) -> CliError:
        detail = _extract_detail(response)
        retry_after = _parse_retry_after(response.headers.get("Retry-After"))
        policy = _detect_rate_limit_policy(detail)
        # Server errors and rate limit errors get the richer formatters below.
        if response.status_code == 429:
            budget = describe_rate_limit_policy(policy) if policy else None
            label = f"{policy} ({budget})" if budget else policy
            return RateLimitError(
                message="Rate limited" if not label else f"Rate limited: {label}",
                detail=_format_rate_limit_detail(retry_after, detail),
                retry_after_seconds=retry_after,
                policy=policy,
            )
        if 500 <= response.status_code < 600:
            return ServerError(
                message=f"Server error ({response.status_code})",
                detail=detail or "The Omi API returned an error. Try again, then check status.omi.me.",
            )
        return from_status(response.status_code, detail=detail, retry_after=retry_after, policy=policy)

    def _maybe_log(self, method: str, path: str, response: httpx.Response) -> None:
        if not self._verbose:
            return
        # Use stderr via direct sys.stderr.write to avoid pulling Renderer in here.
        import sys

        sys.stderr.write(
            f"[debug] {method} {path} → {response.status_code} ({response.elapsed.total_seconds():.2f}s)\n"
        )

    @staticmethod
    def _build_headers(profile: Profile) -> dict[str, str]:
        if not profile.is_authenticated():
            raise CliError(
                message="Not authenticated",
                detail="Run `omi auth login` and paste your dev API key. (See `omi auth login --help`.)",
                exit_code=2,
            )
        if profile.auth_method == "api_key":
            assert profile.api_key  # narrowed by is_authenticated
            token = profile.api_key
        else:
            assert profile.id_token
            token = profile.id_token
        return {
            "Authorization": f"Bearer {token}",
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
        }

    def _bearer_headers_for(self, path: str) -> Optional[dict[str, str]]:
        """Per-request credential pick for a dual-credential profile.

        A browser-login profile carries BOTH a Firebase ID token and the
        minted dev key: ``/v1/dev/user/*`` routes authenticate through the
        backend's ``get_api_key_auth`` which only accepts an ``omi_dev_…``
        key — a JWT there 401s. So does ``GET /v1/dev/key``, the dev key
        describing itself, which ``auth login --browser`` calls first.
        ``/v2/*`` (and ``POST /v1/dev/keys``) need the ID token instead. One
        shared client header can't serve both, so the dev-key family
        overrides it here. None → the client's default Authorization applies
        unchanged."""
        p = self._profile
        if p.auth_method == "oauth" and p.api_key and (path.startswith("/v1/dev/user") or path == "/v1/dev/key"):
            return {"Authorization": f"Bearer {p.api_key}"}
        return None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


class _RetryBudget:
    """Tenacity stop rule: the retries left, for one request or shared by several."""

    def __init__(self) -> None:
        self.left = MAX_RETRY_ATTEMPTS - 1

    def __call__(self, _retry_state: RetryCallState) -> bool:
        self.left -= 1
        return self.left < 0


class _RetryableHttp(Exception):
    """Internal sentinel: a retryable HTTP response (5xx or 429).

    ``retry_after`` is populated when the server sent a numeric ``Retry-After``
    header — the wait function reads it to honor the server's hint.
    """

    def __init__(self, response: httpx.Response, *, retry_after: Optional[float] = None) -> None:
        super().__init__(f"retryable HTTP {response.status_code}")
        self.response = response
        self.retry_after = retry_after


# Methods whose replay is unsafe once the request may have reached the server.
# DELETE is included: a lost response or 5xx leaves the resource's removal
# ambiguous, exactly like a POST/PATCH body write.
_AMBIGUOUS_WRITE_METHODS = frozenset({"POST", "PATCH", "DELETE"})


def _may_retry(method: str, exc: BaseException) -> bool:
    """Only replay writes when the failure establishes they were not applied."""
    if isinstance(exc, _RetryableHttp):
        return method not in _AMBIGUOUS_WRITE_METHODS or exc.response.status_code == 429
    if isinstance(exc, httpx.TransportError):
        return method not in _AMBIGUOUS_WRITE_METHODS or isinstance(
            exc, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)
        )
    return False


def _unknown_write_outcome(method: str, *, response: Optional[httpx.Response] = None) -> ServerError:
    message = f"{method} outcome unknown"
    detail = (
        "The server may have applied this write. It was not retried automatically; "
        "check the resource before retrying."
    )
    if response is not None:
        message += f" (HTTP {response.status_code})"
        server_detail = _extract_detail(response)
        if server_detail:
            detail += f" Server detail: {server_detail}"
    return ServerError(
        message=message,
        detail=detail,
    )


# Module-level wait function so tenacity's introspection (and tests) can find it.
_jittered_backoff = wait_exponential_jitter(initial=0.5, max=8.0)


def _retry_after_exceeds_automatic_wait(retry_after: Optional[float]) -> bool:
    """Return True when the server cooldown exceeds what the CLI will wait."""
    return retry_after is not None and retry_after > MAX_RETRY_AFTER_SECONDS


def _retry_wait(retry_state: RetryCallState) -> float:
    """Wait strategy: server-supplied Retry-After when available, jitter otherwise.

    A 429 or 5xx with ``Retry-After`` at or below
    :data:`MAX_RETRY_AFTER_SECONDS` ends up here as a ``_RetryableHttp`` with
    ``retry_after`` populated and is honored verbatim. Longer hints abort
    automatic retries in ``_request`` before this runs. Without a positive hint,
    and for transport errors, we fall back to exponential jitter.
    """
    outcome = retry_state.outcome
    exc = outcome.exception() if outcome is not None and outcome.failed else None
    if isinstance(exc, _RetryableHttp) and exc.retry_after is not None and exc.retry_after > 0:
        return exc.retry_after
    return float(_jittered_backoff(retry_state))


def _safe_parse_json(response: httpx.Response) -> Any:
    """Parse JSON, falling back to raw text if the body isn't valid JSON.

    This handles edge cases where the backend returns a plain-text error body
    despite a 2xx status (rare, but real for some endpoints).
    """
    try:
        return response.json()
    except (json.JSONDecodeError, ValueError):
        return response.text


def _extract_detail(response: httpx.Response) -> Optional[str]:
    """Pull a human-readable error string out of a response body.

    FastAPI conventionally returns ``{"detail": "..."}`` — handle that, while
    tolerating arbitrary body shapes.
    """
    try:
        body = response.json()
    except (json.JSONDecodeError, ValueError):
        text = response.text.strip()
        return text[:500] if text else None
    if isinstance(body, dict):
        detail = body.get("detail")
        if isinstance(detail, str):
            return detail
        if isinstance(detail, list):
            # FastAPI validation errors come back as a list of dicts.
            return "; ".join(_format_validation_error(e) for e in detail)
        if detail is not None:
            return json.dumps(detail)
        msg = body.get("message")
        if isinstance(msg, str):
            return msg
        error = body.get("error")
        if isinstance(error, str):
            return error
    return None


def _format_validation_error(entry: Any) -> str:
    if not isinstance(entry, dict):
        return str(entry)
    loc = entry.get("loc")
    msg = entry.get("msg") or entry.get("message")
    if loc and msg:
        return f"{'.'.join(str(p) for p in loc)}: {msg}"
    return str(msg or entry)


# RFC 9110 delay-seconds is ``1*DIGIT`` (ASCII digits only).
_DELAY_SECONDS_RE = re.compile(r"[0-9]+")


def _parse_retry_after(value: Optional[str]) -> Optional[float]:
    """Parse the Retry-After header per RFC 9110 (delay-seconds or HTTP-date)."""
    if not value:
        return None
    cleaned = value.strip()
    # float() also accepts signs, fractions, exponents, underscores, inf/nan
    # and non-ASCII digits. None of those are delay-seconds, so only a plain
    # digit run takes the numeric path; anything else falls through to the
    # HTTP-date parse below.
    if _DELAY_SECONDS_RE.fullmatch(cleaned):
        parsed = float(cleaned)
        # A digit run too long for a float overflows to inf, which must not
        # become an infinite cooldown.
        if math.isfinite(parsed):
            return parsed

    try:
        dt = parsedate_to_datetime(cleaned)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        diff = (dt - datetime.now(timezone.utc)).total_seconds()
        return max(0.0, diff)
    except Exception:
        return None


_POLICY_RE = re.compile(r"(dev:[a-zA-Z_]+)")


def _detect_rate_limit_policy(detail: Optional[str]) -> Optional[str]:
    if not detail:
        return None
    match = _POLICY_RE.search(detail)
    return match.group(1) if match else None


def describe_rate_limit_policy(policy: str) -> Optional[str]:
    """Render a known policy's budget as ``25/hr`` or ``30/min``.

    Returns None for a policy this version does not carry, so the caller names
    the policy on its own instead of restating it as its own budget.
    """
    budget = KNOWN_RATE_LIMIT_POLICIES.get(policy)
    if budget is None:
        return None
    max_requests, window_seconds = budget
    unit = _RATE_LIMIT_WINDOW_LABELS.get(window_seconds)
    return f"{max_requests}/{unit}" if unit else f"{max_requests} per {window_seconds}s"


def _format_rate_limit_detail(retry_after: Optional[float], detail: Optional[str]) -> str:
    parts = []
    if retry_after is not None and retry_after > 0:
        parts.append(f"Retry in {retry_after:.0f}s.")
    if detail:
        parts.append(detail)
    return " ".join(parts) if parts else "Slow down and retry shortly."


def path_segment(value: str) -> str:
    """Percent-encode a user-supplied ID for use as a single URL path segment.

    IDs come straight from argv (often from an agent), and are interpolated into
    request paths. Unencoded, ``/`` and ``..`` let an ID escape its resource
    collection — httpx resolves dot-segments, so ``omi goal delete a/../../conversations/X``
    would DELETE a conversation — while ``?`` and ``#`` silently truncate the path.

    Surrounding whitespace is stripped first: shell copy-paste padding is never
    part of an ID, and ``"  ..  "`` must be rejected as a dot segment rather than
    percent-encoded into an unexpected ``%20..%20`` lookup.
    """
    cleaned = value.strip()
    if cleaned in {"", ".", ".."}:
        raise UsageError(
            message=f"Invalid ID: {value!r}",
            detail="IDs cannot be empty, whitespace-only, '.' or '..'.",
        )
    return urllib.parse.quote(cleaned, safe="")


def chunked(seq: list[Any], size: int) -> Iterator[list[Any]]:
    """Yield successive chunks of ``size`` items from ``seq``. Used by batch commands."""
    if size <= 0:
        raise ValueError("size must be positive")
    for i in range(0, len(seq), size):
        yield seq[i : i + size]
