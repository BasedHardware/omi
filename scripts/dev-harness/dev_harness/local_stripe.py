"""``local-stripe``: the default stack's paywall and checkout, without Stripe.

The app's paywall reads ``GET /v1/payments/available-plans``. In production the
backend builds it from the ``STRIPE_*_PRICE_ID`` settings and one live
``stripe.Price.retrieve`` per price. The local stack had neither, so the route
answered 500 and every paywall showed "Unable to load plans".

This module gives the default stack production's price identity and a Stripe
stand-in to serve it:

* Price identity is production's. The price IDs are the literal
  ``STRIPE_*_PRICE_ID`` values in ``backend/deploy/runtime_env/prod.overlay.yaml``,
  each checked against the plan catalog's recognition ledger
  (``backend/config/plan_catalog.json``, environment ``prod``, same plan and
  interval). A mismatch stops ``dev-up``; nothing is invented.
* Amounts are never in the repository: the catalog's ``authority.price_amount``
  is ``stripe_live``. ``make dev-stripe-prices`` (``local_stripe_prices``) reads
  production's Price objects from Stripe with a read key into a cache outside the
  checkout; ``OMI_LOCAL_STRIPE_PRICE_BOOK`` names an explicit override file instead.
  A price neither knows is served at ``PLACEHOLDER_AMOUNTS`` (a cent-scale marker),
  flagged on the checkout page and in ``make dev-status``. There are no built-in
  amounts.
* ``local-stripe`` (``local_stripe_service.py``) answers the Stripe API calls the
  backend makes, on loopback. The backend's Stripe SDK is pointed at it by
  ``install_sdk`` in ``dev_harness.parity_service_app``; backend code is
  unchanged. Checkout opens the stand-in's own hosted page, which never asks for
  a card number, and on "Start trial" sends the backend a signed
  ``checkout.session.completed`` to ``/v1/stripe/webhook``, the event production
  grants Pro on.

The API key and webhook secret are fixed placeholders, not credentials. The
harness never forwards a Stripe credential from the developer's shell, and
``install_sdk`` refuses to point the SDK anywhere but loopback or to run with any
other key. ``OMI_LOCAL_STRIPE=off`` restores the old behaviour (no Stripe).
"""

from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Mapping

from . import safety

if TYPE_CHECKING:
    from .config import HarnessConfig

ENV = "OMI_LOCAL_STRIPE"
_OFF = frozenset({"0", "off", "false", "no", "none"})
PRICE_BOOK_ENV = "OMI_LOCAL_STRIPE_PRICE_BOOK"
PORT_ENV = "OMI_HARNESS_LOCAL_STRIPE_PORT"
PORT_OFFSET = 6  # backend port + 6; fake-llm is +7, local-stt +8, prod-parity +9 and up
SERVICE = "local-stripe"

# Placeholders the backend's Stripe settings carry on the default stack. Neither is a credential.
API_KEY = "sk_test_omi_local_harness_not_real"
WEBHOOK_SECRET = "whsec_omi_local_harness_not_real"

# What the backend process reads (install_sdk) and what the service reads (local_stripe_service).
API_BASE_ENV = "OMI_LOCAL_STRIPE_API_BASE"
PRICES_ENV = "OMI_LOCAL_STRIPE_PRICES"
STATE_ENV = "OMI_LOCAL_STRIPE_STATE"
WEBHOOK_URL_ENV = "OMI_LOCAL_STRIPE_WEBHOOK_URL"
WEBHOOK_SECRET_ENV = "OMI_LOCAL_STRIPE_WEBHOOK_SECRET"
PUBLIC_URL_ENV = "OMI_LOCAL_STRIPE_PUBLIC_URL"

PROD_OVERLAY = Path("backend") / "deploy" / "runtime_env" / "prod.overlay.yaml"
CATALOG = Path("backend") / "config" / "plan_catalog.json"
WEBHOOK_ROUTE = "/v1/stripe/webhook"

_PRICE_ENV_RE = re.compile(r"^STRIPE_[A-Z0-9_]+_PRICE_ID$")
_PRICE_ID_RE = re.compile(r"^price_[A-Za-z0-9]+$")


@dataclass(frozen=True)
class PriceBinding:
    """One production price setting: which plan and interval it sells, and its Stripe price ID."""

    env_var: str
    price_id: str
    plan_id: str
    interval: str
    currency: str
    display_name: str
    product_id: str


def mode_enabled(env: Mapping[str, str] | None = None) -> bool:
    source = os.environ if env is None else env
    return source.get(ENV, "").strip().lower() not in _OFF


def enabled(env: Mapping[str, str] | None = None) -> bool:
    """On for the default stack unless ``OMI_LOCAL_STRIPE=off``. The prod-parity profile composes its own env."""
    from . import prod_parity

    return mode_enabled(env) and not prod_parity.enabled(env)


def port(cfg: "HarnessConfig", env: Mapping[str, str] | None = None) -> int:
    source = os.environ if env is None else env
    raw = source.get(PORT_ENV, "").strip()
    if not raw:
        return cfg.backend_port + PORT_OFFSET
    try:
        value = int(raw)
    except ValueError as exc:
        raise safety.SafetyError(f"{PORT_ENV} must be an integer, got {raw!r}") from exc
    if not 1024 <= value <= 65535:
        raise safety.SafetyError(f"{PORT_ENV} must be between 1024 and 65535, got {value}")
    return value


def url(cfg: "HarnessConfig", env: Mapping[str, str] | None = None) -> str:
    """The API base the backend calls: always loopback."""
    return f"http://127.0.0.1:{port(cfg, env)}"


def public_url(cfg: "HarnessConfig", env: Mapping[str, str] | None = None) -> str:
    """Where a phone opens the hosted checkout page: the address the stack advertises."""
    return f"http://{cfg.dev_advertise_host}:{port(cfg, env)}"


def _overlay_price_values(node: Any, found: dict[str, set[str]]) -> None:
    if isinstance(node, Mapping):
        for key, value in node.items():
            if isinstance(key, str) and _PRICE_ENV_RE.match(key) and isinstance(value, Mapping):
                literal = value.get("value")
                if isinstance(literal, str) and literal.strip():
                    found.setdefault(key, set()).add(literal.strip())
            _overlay_price_values(value, found)
    elif isinstance(node, list):
        for item in node:
            _overlay_price_values(item, found)


def production_price_bindings(repo_root: Path) -> list[PriceBinding]:
    """Production's committed price settings, each verified against the catalog's prod ledger."""
    import yaml

    overlay_path = repo_root / PROD_OVERLAY
    catalog_path = repo_root / CATALOG
    overlay = yaml.safe_load(overlay_path.read_text(encoding="utf-8"))
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))

    found: dict[str, set[str]] = {}
    _overlay_price_values(overlay, found)

    by_env: dict[str, tuple[Mapping[str, Any], Mapping[str, Any]]] = {}
    for plan in catalog["plans"]:
        for price in (plan.get("billing") or {}).get("prices", []):
            by_env[price["primary_env_var"]] = (plan, price)
    ledger = {
        row["price_id"]: row for row in catalog["recognized_stripe_prices"] if row.get("environment") == "prod"
    }
    products: dict[str, str] = {}
    for row in catalog["recognized_stripe_products"]:
        products.setdefault(row["plan_id"], row["product_id"])

    bindings: list[PriceBinding] = []
    for env_var in sorted(found):
        values = found[env_var]
        if len(values) != 1:
            raise safety.SafetyError(f"{PROD_OVERLAY} binds {env_var} to more than one price: {sorted(values)}")
        price_id = next(iter(values))
        if not _PRICE_ID_RE.match(price_id):
            raise safety.SafetyError(f"{PROD_OVERLAY} {env_var} is not a Stripe price ID: {price_id!r}")
        if env_var not in by_env:
            # A ladder or other non-plan price setting; the default stack does not sell it.
            continue
        plan, price = by_env[env_var]
        row = ledger.get(price_id)
        if row is None or row["plan_id"] != plan["id"] or row["interval"] != price["interval"]:
            raise safety.SafetyError(
                f"{PROD_OVERLAY} {env_var}={price_id} is not the catalog's prod "
                f"{plan['id']}/{price['interval']} price; fix the catalog or the overlay first"
            )
        bindings.append(
            PriceBinding(
                env_var=env_var,
                price_id=price_id,
                plan_id=plan["id"],
                interval=price["interval"],
                currency=price["currency"],
                display_name=plan["display_name"],
                product_id=products.get(plan["id"], f"prod_local_{plan['id']}"),
            )
        )
    if not bindings:
        raise safety.SafetyError(f"{PROD_OVERLAY} binds no plan price; the local paywall would be empty")
    return bindings


# Minor units shown when no amount is known: a marker on screen (US$0.01 a month, US$0.12 a year),
# never a price. The checkout page and ``make dev-status`` say the amounts were not fetched.
PLACEHOLDER_AMOUNTS = {"month": 1, "year": 12}


def price_book_path(env: Mapping[str, str] | None = None) -> Path | None:
    source = os.environ if env is None else env
    configured = source.get(PRICE_BOOK_ENV, "").strip()
    return Path(configured).expanduser() if configured else None


def load_price_book(path: Path) -> dict[tuple[str, str], dict[str, Any]]:
    """``{plan_id: {interval: {unit_amount, currency}}}`` -> ``{(plan_id, interval): {...}}``, validated."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise safety.SafetyError(f"{PRICE_BOOK_ENV} file not found: {path}") from exc
    plans = raw.get("plans") if isinstance(raw, Mapping) else None
    if not isinstance(plans, Mapping):
        raise safety.SafetyError(f"price book {path} needs a top-level 'plans' object")
    book: dict[tuple[str, str], dict[str, Any]] = {}
    for plan_id, intervals in plans.items():
        if not isinstance(intervals, Mapping):
            raise safety.SafetyError(f"price book {path}: plans.{plan_id} must map interval -> amount")
        for interval, entry in intervals.items():
            amount = entry.get("unit_amount") if isinstance(entry, Mapping) else None
            currency = entry.get("currency") if isinstance(entry, Mapping) else None
            if interval not in ("month", "year") or type(amount) is not int or amount <= 0:
                raise safety.SafetyError(
                    f"price book {path}: plans.{plan_id}.{interval} needs a positive integer unit_amount"
                )
            if not isinstance(currency, str) or len(currency) != 3:
                raise safety.SafetyError(f"price book {path}: plans.{plan_id}.{interval} needs a currency code")
            book[(str(plan_id), str(interval))] = {"unit_amount": amount, "currency": currency.lower()}
    return book


def resolve_prices(
    bindings: list[PriceBinding], *, book: Path | None, cache: Path
) -> tuple[list[dict[str, Any]], str | None]:
    """Each binding with its amount and where it came from; plus the cache's fetch time.

    ``OMI_LOCAL_STRIPE_PRICE_BOOK``, when set, is the only source. Otherwise the Stripe price cache
    (``make dev-stripe-prices``). A price neither knows gets ``PLACEHOLDER_AMOUNTS`` and
    ``amount_source: placeholder``; there is no other fallback.
    """
    from . import local_stripe_prices

    book_entries = load_price_book(book) if book is not None else None
    cached = None if book_entries is not None else local_stripe_prices.load_cache(cache)
    rows: list[dict[str, Any]] = []
    for binding in bindings:
        row = {**asdict(binding), "product_name": None}
        if book_entries is not None:
            entry = book_entries.get((binding.plan_id, binding.interval))
            source = "book"
        else:
            entry = (cached or {}).get("prices", {}).get(binding.price_id)
            source = "stripe"
            if entry is not None and entry["interval"] != binding.interval:
                raise safety.SafetyError(
                    f"Stripe price cache: {binding.price_id} is {entry['interval']}ly, "
                    f"the catalog sells it {binding.interval}ly; fetch again"
                )
        if entry is not None and entry["currency"] != binding.currency:
            raise safety.SafetyError(
                f"{source} amount for {binding.plan_id}/{binding.interval} is {entry['currency']}, "
                f"the catalog sells it in {binding.currency}"
            )
        if entry is None:
            row.update(unit_amount=PLACEHOLDER_AMOUNTS[binding.interval], amount_source="placeholder")
        else:
            row.update(unit_amount=entry["unit_amount"], amount_source=source, product_name=entry.get("product_name"))
        rows.append(row)
    return rows, (cached or {}).get("fetched_at")


def served_prices(repo_root: Path, env: Mapping[str, str] | None = None) -> list[dict[str, Any]]:
    """What the service answers for ``/v1/prices/{id}``: production identity plus the resolved amount."""
    from . import local_stripe_prices

    rows, _ = resolve_prices(
        production_price_bindings(repo_root), book=price_book_path(env), cache=local_stripe_prices.cache_path(env)
    )
    return rows


def backend_env(cfg: "HarnessConfig", env: Mapping[str, str] | None = None) -> dict[str, str]:
    """Production's price settings plus the placeholders that point the backend's SDK at ``local-stripe``."""
    values = {
        "STRIPE_API_KEY": API_KEY,
        "STRIPE_WEBHOOK_SECRET": WEBHOOK_SECRET,
        API_BASE_ENV: url(cfg, env),
    }
    values.update({binding.env_var: binding.price_id for binding in production_price_bindings(cfg.repo_root)})
    return values


def apply_to_backend_env(cfg: "HarnessConfig", child: dict[str, str], env: Mapping[str, str] | None = None) -> None:
    if enabled(env):
        child.update(backend_env(cfg, env))


def state_path(cfg: "HarnessConfig") -> Path:
    return cfg.layout.services_dir / "stripe" / "state.json"


def service_env(cfg: "HarnessConfig", env: Mapping[str, str] | None = None) -> dict[str, str]:
    from . import local_stripe_prices

    served_prices(cfg.repo_root, env)  # a malformed book or cache stops dev-up here, not at first request
    extra = {
        "PYTHONUNBUFFERED": "1",
        # Identity only; the service resolves amounts on every request, so a fetch needs no restart.
        PRICES_ENV: json.dumps([asdict(b) for b in production_price_bindings(cfg.repo_root)], sort_keys=True),
        local_stripe_prices.CACHE_ENV: str(local_stripe_prices.cache_path(env)),
        STATE_ENV: str(state_path(cfg)),
        WEBHOOK_URL_ENV: f"{cfg.backend_url}{WEBHOOK_ROUTE}",
        WEBHOOK_SECRET_ENV: WEBHOOK_SECRET,
        PUBLIC_URL_ENV: public_url(cfg, env),
    }
    book = price_book_path(env)
    if book is not None:
        extra[PRICE_BOOK_ENV] = str(book.resolve())
    return safety.build_child_env(provider_mode=cfg.provider_mode, extra=extra)


def command(cfg: "HarnessConfig", env: Mapping[str, str] | None = None) -> list[str]:
    return [
        sys.executable,
        "-m",
        "dev_harness.local_stripe_service",
        "--host",
        cfg.dev_bind_host,
        "--port",
        str(port(cfg, env)),
    ]


def status_line(cfg: "HarnessConfig", env: Mapping[str, str] | None = None) -> str | None:
    if not enabled(env):
        return None
    from . import local_stripe_prices

    cache = local_stripe_prices.cache_path(env)
    try:
        rows, fetched_at = resolve_prices(production_price_bindings(cfg.repo_root), book=price_book_path(env), cache=cache)
    except safety.SafetyError as exc:
        return f"billing: {SERVICE} unavailable ({exc})"
    head = f"billing: {SERVICE} at {url(cfg, env)} (production price IDs; checkout is local and moves no money)"
    placeholder = sorted(f"{r['plan_id']}/{r['interval']}" for r in rows if r["amount_source"] == "placeholder")
    book = price_book_path(env)
    if book is not None:
        source = f"amounts: {PRICE_BOOK_ENV} {book}"
    elif fetched_at:
        source = f"amounts: Stripe, fetched {fetched_at} ({cache})"
    else:
        source = f"amounts: not fetched (no cache at {cache})"
    lines = [head, f"  {source}"]
    if placeholder:
        lines.append(
            f"  PLACEHOLDER amounts (US$0.01 a month, US$0.12 a year; not prices) for {', '.join(placeholder)}. "
            f"Fetch production's: {local_stripe_prices.FETCH_COMMAND}"
        )
    return "\n".join(lines)


def install_sdk(env: Mapping[str, str] | None = None) -> str | None:
    """Point the backend's Stripe SDK at ``local-stripe``. Runs in the backend process before ``main`` imports.

    No-op unless the harness set ``OMI_LOCAL_STRIPE_API_BASE``. Refuses a non-loopback base or any key but the
    placeholder, so a real Stripe key can never be sent to the stand-in and the stand-in can never be a remote host.
    """
    source = os.environ if env is None else env
    base = source.get(API_BASE_ENV, "").strip()
    if not base:
        return None
    if not safety.is_loopback_host(base):
        raise safety.SafetyError(f"{API_BASE_ENV} must be a loopback address, got {base!r}")
    if source.get("STRIPE_API_KEY", "") != API_KEY:
        raise safety.SafetyError(f"{API_BASE_ENV} is set but STRIPE_API_KEY is not the local placeholder")
    import stripe

    stripe.api_key = API_KEY
    stripe.api_base = base
    stripe.connect_api_base = base
    stripe.upload_api_base = base
    stripe.max_network_retries = 0
    return base
