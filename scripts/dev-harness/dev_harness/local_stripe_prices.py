"""``make dev-stripe-prices``: read production's plan prices from Stripe into a local cache.

Amounts are never in the repository (``plan_catalog.json`` ``authority.price_amount`` is
``stripe_live``), so the local Stripe stand-in learns them from this cache. The fetch is a
deliberate, one-off step, separate from ``dev-up``, because it needs a Stripe key:

* It asks for exactly the production price IDs ``local_stripe.production_price_bindings`` reads
  from ``backend/deploy/runtime_env/prod.overlay.yaml``, one ``GET /v1/prices/<id>`` each (with
  ``expand[]=product`` so the product name comes in the same response). No other Stripe object, no
  write.
* The key (``OMI_LOCAL_STRIPE_PRICE_READ_KEY``) goes only into the ``Authorization`` header. It is
  never logged, never written, never put in a URL, and never reaches a child process:
  ``dev-stripe-prices.sh`` takes it out of the environment and passes it on stdin, every other
  harness wrapper unsets it, ``cli.main`` removes it from its own environment, and
  ``safety.build_child_env`` strips it. Error text is redacted before it is printed.
* The cache holds only ``id``, ``unit_amount``, ``currency``, ``interval`` and ``product_name`` per
  price, plus the fetch time. It is written only when every price was read and checked against the
  catalog (plan interval and currency), so a partial or mismatched answer leaves the old cache.
  It lives outside the repository: ``$OMI_LOCAL_STRIPE_PRICE_CACHE``, else
  ``${XDG_CACHE_HOME:-~/.cache}/omi-dev-harness/stripe-prices.json``, shared by every checkout and
  instance on the machine, since production's prices are the same for all of them.

The HTTP transport is injected, so tests never reach the network.
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Mapping, TextIO
from urllib.parse import quote

from . import safety

if TYPE_CHECKING:
    from .local_stripe import PriceBinding

READ_KEY_ENV = "OMI_LOCAL_STRIPE_PRICE_READ_KEY"
CACHE_ENV = "OMI_LOCAL_STRIPE_PRICE_CACHE"
STRIPE_API = "https://api.stripe.com"
CACHE_SCHEMA_VERSION = 1
CACHE_FIELDS = ("id", "unit_amount", "currency", "interval", "product_name")
# The key is typed, not echoed, and never lands in shell history.
FETCH_COMMAND = f"read -rs {READ_KEY_ENV} && export {READ_KEY_ENV} && make dev-stripe-prices; unset {READ_KEY_ENV}"

_KEY_RE = re.compile(r"^(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{8,}$")
# Anything shaped like a Stripe secret, restricted or publishable key, wherever it appears.
_ANY_KEY_RE = re.compile(r"(?:sk|rk|pk)_(?:live|test)_[A-Za-z0-9*]+")

# (url, headers) -> (HTTP status, body). GET only.
Transport = Callable[[str, Mapping[str, str]], "tuple[int, bytes]"]


class PriceFetchError(RuntimeError):
    """A fetch that wrote nothing. Its message is already redacted."""


def redact(text: str, key: str | None) -> str:
    if key:
        text = text.replace(key, "[redacted]")
    return _ANY_KEY_RE.sub("[redacted]", text)


def cache_path(env: Mapping[str, str] | None = None) -> Path:
    source = os.environ if env is None else env
    configured = source.get(CACHE_ENV, "").strip()
    if configured:
        return Path(configured).expanduser()
    base = source.get("XDG_CACHE_HOME", "").strip() or str(Path(source.get("HOME", "~")) / ".cache")
    return Path(base).expanduser() / "omi-dev-harness" / "stripe-prices.json"


def price_url(price_id: str) -> str:
    return f"{STRIPE_API}/v1/prices/{quote(price_id, safe='')}?expand%5B%5D=product"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the Authorization header to another URL: refuse it."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001 - urllib signature
        raise urllib.error.HTTPError(req.full_url, code, "redirect refused", headers, fp)


def https_transport(url: str, headers: Mapping[str, str]) -> tuple[int, bytes]:
    """The real transport: HTTPS to api.stripe.com only, no redirects, 20 s timeout."""
    if not url.startswith(f"{STRIPE_API}/v1/prices/"):
        raise PriceFetchError("refusing a request outside https://api.stripe.com/v1/prices/")
    opener = urllib.request.build_opener(_NoRedirect())
    request = urllib.request.Request(url, headers=dict(headers), method="GET")
    try:
        with opener.open(request, timeout=20) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read() or b""


def _stripe_error_message(body: bytes) -> str:
    try:
        error = json.loads(body.decode("utf-8")).get("error") or {}
    except (ValueError, AttributeError, UnicodeDecodeError):
        return "unreadable error body"
    parts = [str(error.get(name)) for name in ("type", "code", "message") if error.get(name)]
    return ": ".join(parts) or "no error detail"


def _entry(binding: "PriceBinding", status: int, body: bytes, key: str) -> dict[str, Any]:
    where = f"{binding.price_id} ({binding.plan_id}/{binding.interval})"
    if status != 200:
        raise PriceFetchError(redact(f"Stripe answered HTTP {status} for {where}: {_stripe_error_message(body)}", key))
    try:
        price = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise PriceFetchError(f"Stripe's answer for {where} is not JSON") from None
    recurring = price.get("recurring") if isinstance(price, Mapping) else None
    product = price.get("product") if isinstance(price, Mapping) else None
    amount = price.get("unit_amount") if isinstance(price, Mapping) else None
    checks = {
        "id": isinstance(price, Mapping) and price.get("id") == binding.price_id,
        "object": isinstance(price, Mapping) and price.get("object") == "price",
        "unit_amount": type(amount) is int and amount > 0,
        "currency": isinstance(price, Mapping) and price.get("currency") == binding.currency,
        "recurring.interval": isinstance(recurring, Mapping) and recurring.get("interval") == binding.interval,
        "product.name": isinstance(product, Mapping) and isinstance(product.get("name"), str),
    }
    failed = [name for name, ok in checks.items() if not ok]
    if failed:
        raise PriceFetchError(
            f"Stripe's price {where} does not match the catalog ({binding.currency}/{binding.interval}): "
            f"{', '.join(failed)}"
        )
    return {
        "id": binding.price_id,
        "unit_amount": amount,
        "currency": binding.currency,
        "interval": binding.interval,
        "product_name": product["name"],
    }


def fetch_prices(
    bindings: list["PriceBinding"], key: str, transport: Transport, *, now: datetime | None = None
) -> dict[str, Any]:
    """Read every binding's Price; return the cache document. Raises PriceFetchError (redacted)."""
    if not _KEY_RE.match(key or ""):
        raise PriceFetchError(f"{READ_KEY_ENV} is not a Stripe secret or restricted key (sk_… or rk_…)")
    headers = {"Authorization": f"Bearer {key}", "User-Agent": "omi-dev-harness-price-read/1"}
    prices = []
    for binding in bindings:
        try:
            status, body = transport(price_url(binding.price_id), headers)
        except PriceFetchError as exc:
            raise PriceFetchError(redact(str(exc), key)) from None
        except Exception as exc:  # the transport's own text may quote the request
            raise PriceFetchError(
                redact(f"request for {binding.price_id} failed: {type(exc).__name__}: {exc}", key)
            ) from None
        prices.append(_entry(binding, status, body, key))
    fetched_at = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"schema_version": CACHE_SCHEMA_VERSION, "fetched_at": fetched_at, "prices": prices}


def write_cache(path: Path, document: Mapping[str, Any], repo_root: Path) -> None:
    resolved = path.expanduser().resolve()
    repo = repo_root.resolve()
    if resolved == repo or repo in resolved.parents:
        raise safety.SafetyError(f"the Stripe price cache must be outside the repository: {resolved}")
    resolved.parent.mkdir(parents=True, exist_ok=True)
    tmp = resolved.with_name(resolved.name + ".tmp")
    tmp.write_text(json.dumps(document, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(resolved)


def load_cache(path: Path) -> dict[str, Any] | None:
    """The cache document, or None when there is none. A malformed cache is an error, never ignored."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except ValueError as exc:
        raise safety.SafetyError(f"Stripe price cache {path} is not JSON; delete it and fetch again") from exc
    prices = raw.get("prices") if isinstance(raw, Mapping) else None
    if (
        not isinstance(raw, Mapping)
        or raw.get("schema_version") != CACHE_SCHEMA_VERSION
        or not isinstance(raw.get("fetched_at"), str)
        or not isinstance(prices, list)
    ):
        raise safety.SafetyError(f"Stripe price cache {path} has an unknown shape; delete it and fetch again")
    for entry in prices:
        if (
            not isinstance(entry, Mapping)
            or set(entry) != set(CACHE_FIELDS)
            or type(entry["unit_amount"]) is not int
            or entry["unit_amount"] <= 0
            or entry["interval"] not in ("month", "year")
        ):
            raise safety.SafetyError(f"Stripe price cache {path} has a malformed entry; delete it and fetch again")
    return {"fetched_at": raw["fetched_at"], "prices": {entry["id"]: dict(entry) for entry in prices}}


def read_key_from(stream: TextIO) -> str:
    return stream.read().strip()


def run(
    repo_root: Path,
    key: str | None,
    *,
    transport: Transport = https_transport,
    path: Path | None = None,
    now: datetime | None = None,
    out: TextIO = sys.stdout,
) -> int:
    """The command behind ``make dev-stripe-prices``. 0 written, 2 nothing written."""
    from . import local_stripe

    target = path or cache_path()
    if not key:
        print(f"No {READ_KEY_ENV}: nothing fetched. Run: {FETCH_COMMAND}", file=out)
        print(f"Cache: {target}", file=out)
        return 2
    bindings = local_stripe.production_price_bindings(repo_root)
    try:
        document = fetch_prices(bindings, key, transport, now=now)
    except PriceFetchError as exc:
        print(f"Stripe price fetch failed, cache unchanged: {redact(str(exc), key)}", file=out)
        return 2
    write_cache(target, document, repo_root)
    for entry in document["prices"]:
        print(
            f"{entry['id']} {entry['product_name']} {entry['interval']}: "
            f"{entry['unit_amount']} {entry['currency']} (minor units)",
            file=out,
        )
    print(f"Wrote {len(document['prices'])} prices fetched at {document['fetched_at']} to {target}", file=out)
    print("A running local-stripe picks them up on its next request; no restart needed.", file=out)
    return 0
