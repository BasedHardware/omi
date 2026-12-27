"""The default stack's Stripe stand-in (``local-stripe``). See ``dev_harness.local_stripe``.

Answers the Stripe API calls the backend's own SDK makes, on loopback, for
production's price IDs. Amounts are resolved on every request
(``local_stripe.resolve_prices``): the override book, else the cache
``make dev-stripe-prices`` wrote from Stripe, else a cent-scale placeholder that
the checkout page flags. It also serves the two pages Stripe would host:

* ``/checkout/<session>``: the Checkout page the app's webview opens. It shows the
  plan, the amount, the trial terms the backend wrote into the session, and a
  "local test checkout, no money moves" notice. It never asks for a card.
  "Start trial" (or "Subscribe") creates the customer and the subscription
  (``trialing`` for a trial session), sends the backend a signed
  ``checkout.session.completed`` and ``customer.subscription.created`` to
  ``/v1/stripe/webhook`` and only then sends the browser to the session's
  ``success_url``, which the app's webview recognises as a completed purchase.
  "Simulate a declined card" changes nothing, as a declined card changes nothing.
* ``/portal/<customer>``: the billing portal ("Manage subscription"). Cancel and
  renew set ``cancel_at_period_end`` and send ``customer.subscription.updated``.

State (customers, sessions, subscriptions) is one JSON file under the instance's
state root, so it survives a backend restart and ``make dev-reset`` clears it.
An API route this stand-in does not implement answers a Stripe-shaped 404 and
logs ``unimplemented``, never a made-up success.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import hmac
import html
import json
import os
import queue
import re
import secrets
import threading
import time
import urllib.error
import urllib.request
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from dataclasses import asdict, fields
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from . import local_stripe, local_stripe_prices, safety

# Subscription update fields this stand-in models; anything else is a 400 that changes nothing.
_MODIFIABLE = frozenset(
    {
        "metadata",
        "cancel_at_period_end",
        "cancellation_details",
        "items",
        "proration_behavior",
        "payment_behavior",
        "trial_end",
        "billing_cycle_anchor",
        "expand",
    }
)
_SEARCH_FIELDS = {"subscriptions": frozenset({"status", "customer"}), "customers": frozenset({"email", "name"})}
_SEARCH_CLAUSE = re.compile(
    r"""^\s*(?:metadata\[['"](?P<key>[^'"]+)['"]\]|(?P<field>[a-z_]+))\s*:\s*['"](?P<value>[^'"]*)['"]\s*$"""
)
_BINDING_FIELDS = tuple(f.name for f in fields(local_stripe.PriceBinding))
API_VERSION = "2024-06-20"
_DAY = 86_400
_PERIOD_SECONDS = {"month": 30 * _DAY, "year": 365 * _DAY}
WEBHOOK_ATTEMPTS = 3


def log(message: str) -> None:
    print(f"local-stripe: {message}", flush=True)


def _new_id(prefix: str) -> str:
    return f"{prefix}_local{secrets.token_hex(8)}"


def decode_form(pairs: list[tuple[str, str]]) -> dict[str, Any]:
    """Stripe's bracket form encoding (``a[b][0][c]=v``) to nested dicts and lists."""
    root: dict[str, Any] = {}
    for key, value in pairs:
        parts = key.replace("]", "").split("[")
        node = root
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = value

    def listify(node: Any) -> Any:
        if isinstance(node, dict):
            converted = {k: listify(v) for k, v in node.items()}
            if converted and all(k.isdigit() for k in converted):
                return [converted[k] for k in sorted(converted, key=int)]
            return converted
        return node

    return listify(root)


def _bool(value: Any) -> bool:
    return value is True or (isinstance(value, str) and value.lower() == "true")


def sign(payload: bytes, secret: str, timestamp: int | None = None) -> str:
    """A ``Stripe-Signature`` header value, the scheme ``stripe.Webhook.construct_event`` verifies."""
    ts = int(time.time()) if timestamp is None else timestamp
    digest = hmac.new(secret.encode(), f"{ts}.".encode() + payload, hashlib.sha256).hexdigest()
    return f"t={ts},v1={digest}"


class StripeError(Exception):
    def __init__(self, status: int, message: str, *, code: str | None = None, param: str | None = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.param = param

    def body(self) -> dict[str, Any]:
        error: dict[str, Any] = {"type": "invalid_request_error", "message": str(self)}
        if self.code:
            error["code"] = self.code
        if self.param:
            error["param"] = self.param
        return {"error": error}


def _missing(kind: str, object_id: str) -> StripeError:
    return StripeError(404, f"No such {kind}: '{object_id}'", code="resource_missing", param="id")


class Store:
    """Customers, Checkout Sessions and subscriptions, persisted as one JSON file."""

    def __init__(
        self,
        path: Path | None,
        prices: list[Mapping[str, Any]],
        *,
        cache: Path,
        book: Path | None = None,
    ):
        self.path = path
        self.lock = threading.RLock()
        self.bindings = [local_stripe.PriceBinding(**{f: row[f] for f in _BINDING_FIELDS}) for row in prices]
        self.prices = {binding.price_id: asdict(binding) for binding in self.bindings}
        self.cache = cache
        self.book = book
        self.data: dict[str, dict[str, Any]] = {"customers": {}, "sessions": {}, "subscriptions": {}}
        if path is not None and path.is_file():
            loaded = json.loads(path.read_text(encoding="utf-8"))
            for key in self.data:
                self.data[key] = dict(loaded.get(key) or {})

    def save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=1, sort_keys=True), encoding="utf-8")
        tmp.replace(self.path)

    # Prices -----------------------------------------------------------------------------------------------------

    def amounts(self) -> dict[str, dict[str, Any]]:
        """Amounts as of now: the override book, else the Stripe price cache, else placeholders. Read per request."""
        try:
            rows, _ = local_stripe.resolve_prices(self.bindings, book=self.book, cache=self.cache)
        except safety.SafetyError as exc:
            log(f"price amounts unavailable: {exc}")
            raise StripeError(500, f"local-stripe price amounts unavailable: {exc}") from exc
        return {row["price_id"]: row for row in rows}

    def price(self, price_id: str) -> dict[str, Any]:
        row = self.amounts().get(price_id)
        if row is None:
            raise _missing("price", price_id)
        return {
            "id": price_id,
            "object": "price",
            "active": True,
            "billing_scheme": "per_unit",
            "created": 0,
            "currency": row["currency"],
            "custom_unit_amount": None,
            "livemode": False,
            "lookup_key": None,
            "metadata": {},
            "nickname": f"{row['display_name']} {row['interval']}ly",
            "product": row["product_id"],
            "recurring": {
                "aggregate_usage": None,
                "interval": row["interval"],
                "interval_count": 1,
                "trial_period_days": None,
                "usage_type": "licensed",
            },
            "tax_behavior": "unspecified",
            "tiers_mode": None,
            "transform_quantity": None,
            "type": "recurring",
            "unit_amount": row["unit_amount"],
            "unit_amount_decimal": str(row["unit_amount"]),
        }

    def product(self, product_id: str) -> dict[str, Any]:
        for row in self.prices.values():
            if row["product_id"] == product_id:
                names = [r["product_name"] for r in self.amounts().values() if r["product_id"] == product_id]
                return {
                    "id": product_id,
                    "object": "product",
                    "active": True,
                    "livemode": False,
                    "metadata": {},
                    "name": next((name for name in names if name), row["display_name"]),
                }
        raise _missing("product", product_id)

    # Checkout ---------------------------------------------------------------------------------------------------

    def create_session(self, params: Mapping[str, Any], public_url: str) -> dict[str, Any]:
        items = params.get("line_items") or []
        if not items or not isinstance(items, list) or not items[0].get("price"):
            raise StripeError(400, "line_items[0][price] is required", param="line_items")
        price = self.price(str(items[0]["price"]))
        if params.get("mode") != "subscription":
            raise StripeError(400, "This stand-in only sells subscriptions (mode=subscription)", param="mode")
        subscription_data = params.get("subscription_data") or {}
        trial_days = subscription_data.get("trial_period_days")
        session_id = _new_id("cs_test")
        session = {
            "id": session_id,
            "object": "checkout.session",
            "client_reference_id": params.get("client_reference_id"),
            "currency": price["currency"],
            "customer": params.get("customer"),
            "custom_text": params.get("custom_text") or {},
            "livemode": False,
            "locale": params.get("locale"),
            "metadata": dict(params.get("metadata") or {}),
            "mode": "subscription",
            "payment_status": "unpaid",
            "price": price["id"],
            "status": "open",
            "subscription": None,
            "subscription_data": {
                "metadata": dict(subscription_data.get("metadata") or {}),
                "trial_period_days": int(trial_days) if trial_days else None,
            },
            "success_url": params.get("success_url"),
            "cancel_url": params.get("cancel_url"),
            "amount_total": 0 if trial_days else price["unit_amount"],
            "url": f"{public_url}/checkout/{session_id}",
            "created": int(time.time()),
        }
        with self.lock:
            self.data["sessions"][session_id] = session
            self.save()
        return session

    def session(self, session_id: str) -> dict[str, Any]:
        session = self.data["sessions"].get(session_id)
        if session is None:
            raise _missing("checkout.session", session_id)
        return session

    def complete_session(self, session_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
        """Customer + subscription for an open session; the session's state as Stripe has it after payment."""
        with self.lock:
            session = self.session(session_id)
            if session["status"] != "open":
                raise StripeError(400, "This Checkout Session is no longer open")
            now = int(time.time())
            price = self.price(session["price"])
            customer_id = session.get("customer")
            if not customer_id:
                customer_id = _new_id("cus")
                self.data["customers"][customer_id] = {
                    "id": customer_id,
                    "object": "customer",
                    "created": now,
                    "email": None,
                    "livemode": False,
                    "metadata": {"uid": session.get("client_reference_id") or ""},
                    "invoice_settings": {"default_payment_method": "pm_local_test_card"},
                }
            trial_days = session["subscription_data"].get("trial_period_days")
            period = _PERIOD_SECONDS[price["recurring"]["interval"]]
            period_end = now + trial_days * _DAY if trial_days else now + period
            subscription_id = _new_id("sub")
            subscription = {
                "id": subscription_id,
                "object": "subscription",
                "billing_cycle_anchor": period_end if trial_days else now,
                "cancel_at": None,
                "cancel_at_period_end": False,
                "canceled_at": None,
                "collection_method": "charge_automatically",
                "created": now,
                "currency": price["currency"],
                "current_period_end": period_end,
                "current_period_start": now,
                "customer": customer_id,
                "default_payment_method": "pm_local_test_card",
                "discount": None,
                "discounts": [],
                "ended_at": None,
                "items": {
                    "object": "list",
                    "data": [
                        {
                            "id": _new_id("si"),
                            "object": "subscription_item",
                            "current_period_end": period_end,
                            "current_period_start": now,
                            "price": price,
                            "quantity": 1,
                            "subscription": subscription_id,
                        }
                    ],
                    "has_more": False,
                },
                "latest_invoice": None,
                "livemode": False,
                "metadata": dict(session["subscription_data"].get("metadata") or {}),
                "pending_update": None,
                "schedule": None,
                "start_date": now,
                "status": "trialing" if trial_days else "active",
                "trial_end": period_end if trial_days else None,
                "trial_start": now if trial_days else None,
            }
            self.data["subscriptions"][subscription_id] = subscription
            session.update(
                {
                    "customer": customer_id,
                    "subscription": subscription_id,
                    "status": "complete",
                    "payment_status": "no_payment_required" if trial_days else "paid",
                }
            )
            self.save()
            return dict(session), dict(subscription)

    # Subscriptions and customers --------------------------------------------------------------------------------

    def subscription(self, subscription_id: str) -> dict[str, Any]:
        subscription = self.data["subscriptions"].get(subscription_id)
        if subscription is None:
            raise _missing("subscription", subscription_id)
        return subscription

    def modify_subscription(self, subscription_id: str, params: Mapping[str, Any]) -> tuple[dict, dict]:
        """Stripe's subscription update for the fields the backend sends; returns (subscription, previous_attributes).

        Everything is validated before anything changes. A field this stand-in does not model (``discounts``,
        say) is a 400 that changes nothing, never a silent success the backend would report to the app.
        """
        with self.lock:
            subscription = self.subscription(subscription_id)
            unsupported = sorted(set(params) - _MODIFIABLE)
            if unsupported:
                raise StripeError(
                    400,
                    f"local-stripe does not model {', '.join(unsupported)} on a subscription update; nothing changed",
                    param=unsupported[0],
                )
            if subscription["status"] == "canceled" and set(params) - {"metadata", "cancellation_details", "expand"}:
                raise StripeError(400, "A canceled subscription can only update its cancellation_details and metadata.")
            item = subscription["items"]["data"][0]
            new_price = self._replacement_price(subscription, item, params.get("items"))
            trial_end = params.get("trial_end")
            if trial_end is not None and trial_end != "now":
                if not str(trial_end).isdigit() or int(trial_end) != subscription.get("trial_end"):
                    raise StripeError(
                        400, "local-stripe models trial_end only as the current trial end or 'now'", param="trial_end"
                    )
            anchor = params.get("billing_cycle_anchor")
            if anchor not in (None, "now", "unchanged"):
                raise StripeError(400, f"Invalid billing_cycle_anchor: {anchor!r}", param="billing_cycle_anchor")

            now = int(time.time())
            previous: dict[str, Any] = {}
            if "metadata" in params:
                previous["metadata"] = dict(subscription["metadata"])
                subscription["metadata"].update(params["metadata"] or {})
            if "cancel_at_period_end" in params:
                value = _bool(params["cancel_at_period_end"])
                if value != subscription["cancel_at_period_end"]:
                    previous["cancel_at_period_end"] = subscription["cancel_at_period_end"]
                    subscription["cancel_at_period_end"] = value
                    subscription["cancel_at"] = subscription["current_period_end"] if value else None
                    subscription["canceled_at"] = now if value else None
            interval_changed = False
            if new_price is not None and new_price["id"] != item["price"]["id"]:
                previous["items"] = copy.deepcopy(subscription["items"])
                interval_changed = new_price["recurring"]["interval"] != item["price"]["recurring"]["interval"]
                item["price"] = new_price
            ending_trial = trial_end == "now" and subscription["status"] == "trialing"
            if ending_trial:
                previous.update(status="trialing", trial_end=subscription["trial_end"])
                subscription.update(status="active", trial_end=now)
            # Stripe restarts the billing period when the trial ends, when asked to, or when the interval
            # changes outside a trial. A trialing interval change keeps the trial end as the period end.
            if ending_trial or anchor == "now" or (interval_changed and subscription["status"] != "trialing"):
                previous.setdefault("current_period_start", subscription["current_period_start"])
                previous.setdefault("current_period_end", subscription["current_period_end"])
                end = now + _PERIOD_SECONDS[item["price"]["recurring"]["interval"]]
                subscription.update(current_period_start=now, current_period_end=end, billing_cycle_anchor=now)
                item.update(current_period_start=now, current_period_end=end)
            self.save()
            return dict(subscription), previous

    def _replacement_price(
        self, subscription: Mapping[str, Any], item: Mapping[str, Any], items: Any
    ) -> dict[str, Any] | None:
        """The price an ``items`` update moves the one subscription item to, validated; None without one."""
        if items is None:
            return None
        if not isinstance(items, list) or len(items) != 1 or not isinstance(items[0], Mapping):
            raise StripeError(400, "local-stripe models a single-item replacement", param="items")
        update = items[0]
        if set(update) - {"id", "price", "quantity"}:
            raise StripeError(400, "local-stripe models only id, price and quantity on items", param="items[0]")
        if update.get("id") != item["id"]:
            raise StripeError(
                400, f"No such subscription item: '{update.get('id')}'", code="resource_missing", param="items[0][id]"
            )
        if str(update.get("quantity", "1")) != "1":
            raise StripeError(400, "local-stripe models quantity 1 only", param="items[0][quantity]")
        if "price" not in update:
            return None
        try:
            price = self.price(str(update["price"]))
        except StripeError:
            raise StripeError(
                400, f"No such price: '{update['price']}'", code="resource_missing", param="items[0][price]"
            ) from None
        if price["currency"] != subscription["currency"]:
            raise StripeError(400, "The price's currency must match the subscription's", param="items[0][price]")
        return price

    def search(self, kind: str, query: str) -> list[dict[str, Any]]:
        """Stripe Search for subscriptions or customers: ``field:'v'`` and ``metadata['k']:'v'`` joined by AND."""
        clauses = [clause for clause in re.split(r"\s+AND\s+", query.strip()) if clause]
        if not clauses or re.search(r"\s+OR\s+", query):
            raise StripeError(400, f"local-stripe search supports clauses joined by AND only: {query!r}", param="query")
        fields = _SEARCH_FIELDS[kind]
        matchers = []
        for clause in clauses:
            match = _SEARCH_CLAUSE.match(clause)
            if match is None or (match["field"] and match["field"] not in fields):
                raise StripeError(400, f"local-stripe cannot search {kind} by {clause!r}", param="query")
            matchers.append(match)

        def hit(row: Mapping[str, Any]) -> bool:
            for match in matchers:
                actual = (row.get("metadata") or {}).get(match["key"]) if match["key"] else row.get(match["field"])
                if actual != match["value"]:
                    return False
            return True

        return [row for row in self.data[kind].values() if hit(row)]

    def cancel_subscription(self, subscription_id: str) -> dict[str, Any]:
        with self.lock:
            subscription = self.subscription(subscription_id)
            now = int(time.time())
            subscription.update({"status": "canceled", "canceled_at": now, "ended_at": now})
            self.save()
            return dict(subscription)

    def list_subscriptions(self, query: Mapping[str, Any]) -> list[dict[str, Any]]:
        rows = list(self.data["subscriptions"].values())
        if query.get("customer"):
            rows = [row for row in rows if row["customer"] == query["customer"]]
        status = query.get("status")
        if status and status != "all":
            rows = [row for row in rows if row["status"] == status]
        elif not status:
            rows = [row for row in rows if row["status"] != "canceled"]
        return rows

    def customer(self, customer_id: str) -> dict[str, Any]:
        customer = self.data["customers"].get(customer_id)
        if customer is None:
            raise _missing("customer", customer_id)
        return customer


def _list(data: list[Any], url: str) -> dict[str, Any]:
    return {"object": "list", "data": data, "has_more": False, "url": url}


def _search(data: list[Any], url: str) -> dict[str, Any]:
    return {"object": "search_result", "data": data, "has_more": False, "next_page": None, "url": url}


def build_event(event_type: str, obj: Mapping[str, Any], previous: Mapping[str, Any] | None = None) -> dict:
    data: dict[str, Any] = {"object": obj}
    if previous:
        data["previous_attributes"] = dict(previous)
    return {
        "id": _new_id("evt"),
        "object": "event",
        "api_version": API_VERSION,
        "created": int(time.time()),
        "data": data,
        "livemode": False,
        "pending_webhooks": 1,
        "request": {"id": None, "idempotency_key": None},
        "type": event_type,
    }


class WebhookSender:
    def __init__(self, url: str, secret: str):
        self.url = url
        self.secret = secret
        self._queue: "queue.Queue[Mapping[str, Any]]" = queue.Queue()
        self._worker: threading.Thread | None = None

    def send_later(self, event: Mapping[str, Any]) -> None:
        """Deliver after the current API response, in order, as Stripe does.

        An API call the backend makes while it is still handling a webhook (it updates the new
        subscription's metadata inside ``checkout.session.completed``) must not wait on a second
        delivery to the same backend.
        """
        if self._worker is None:
            self._worker = threading.Thread(target=self._drain, name="local-stripe-webhooks", daemon=True)
            self._worker.start()
        self._queue.put(event)

    def _drain(self) -> None:
        while True:
            event = self._queue.get()
            time.sleep(0.2)
            self.send(event)

    def send(self, event: Mapping[str, Any]) -> bool:
        """Deliver one signed event; True on a 2xx. Retries like Stripe would, only much sooner."""
        payload = json.dumps(event, separators=(",", ":")).encode()
        for attempt in range(1, WEBHOOK_ATTEMPTS + 1):
            request = urllib.request.Request(
                self.url,
                data=payload,
                method="POST",
                headers={"Content-Type": "application/json", "Stripe-Signature": sign(payload, self.secret)},
            )
            try:
                with urllib.request.urlopen(request, timeout=30) as response:
                    log(f"webhook {event['type']} {event['id']} delivered (HTTP {response.status})")
                    return True
            except urllib.error.HTTPError as exc:
                log(f"webhook {event['type']} {event['id']} attempt {attempt}: HTTP {exc.code}")
            except (urllib.error.URLError, OSError) as exc:
                log(f"webhook {event['type']} {event['id']} attempt {attempt}: {exc}")
            time.sleep(0.5 * attempt)
        return False


def device_url(target: str | None, host_header: str | None) -> str | None:
    """A loopback redirect target re-addressed to the host the device reached this page on.

    The backend writes ``success_url`` from its own loopback ``BASE_API_URL``; a phone cannot open
    127.0.0.1, and the app's webview matches the success URL against the address it calls the API on.
    """
    if not target:
        return target
    parts = urlsplit(target)
    device_host = (host_header or "").rsplit(":", 1)[0].strip("[]")
    if not device_host or parts.hostname not in ("127.0.0.1", "localhost"):
        return target
    netloc = f"{device_host}:{parts.port}" if parts.port else device_host
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


def _money(amount: int, currency: str) -> str:
    prefix = "US$" if currency == "usd" else f"{currency.upper()} "
    return f"{prefix}{amount / 100:,.2f}"


_PAGE_STYLE = """
:root { color-scheme: light; --ink:#1a1a1a; --muted:#5f6368; --line:#e3e3e3; --accent:#0a6cff; --warn:#7a4b00; }
* { box-sizing: border-box; }
body { margin:0; font: 16px/1.45 -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; color:var(--ink); background:#f6f7f9; }
main { max-width: 440px; margin: 0 auto; padding: 20px 16px 40px; }
.banner { background:#fff4d6; color:var(--warn); border:1px solid #f0d58a; border-radius:10px; padding:10px 12px; font-size:14px; }
.card { background:#fff; border:1px solid var(--line); border-radius:14px; padding:18px; margin-top:14px; }
h1 { font-size:20px; margin:0 0 4px; } .amount { font-size:28px; font-weight:650; margin:6px 0; }
.muted { color:var(--muted); font-size:14px; } .terms { font-size:14px; color:var(--muted); margin-top:12px; }
button { width:100%; border:0; border-radius:10px; padding:14px; font-size:17px; font-weight:600; margin-top:12px; }
.primary { background:var(--accent); color:#fff; } .secondary { background:#eef0f3; color:var(--ink); }
a { color:var(--accent); } .error { color:#b3261e; font-weight:600; margin-top:12px; }
"""


def _page(title: str, body: str) -> bytes:
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width, initial-scale=1'>"
        f"<title>{html.escape(title)}</title><style>{_PAGE_STYLE}</style></head>"
        f"<body><main>{body}</main></body></html>"
    ).encode()


_BANNER = (
    "<div class='banner'><b>Local test checkout.</b> This is the dev harness's Stripe stand-in: "
    "no card is collected and no money moves.</div>"
)


_PLACEHOLDER_BANNER = (
    "<div class='banner' id='placeholder' style='margin-top:10px;background:#fde7e9;color:#8c1d18;"
    "border-color:#f2b8b5'><b>Prices not fetched.</b> These amounts are placeholders, not prices. "
    f"Run <code>{html.escape(local_stripe_prices.FETCH_COMMAND)}</code>.</div>"
)


def checkout_page(
    store: Store, session: Mapping[str, Any], *, host: str | None = None, error: str | None = None
) -> bytes:
    price = store.price(session["price"])
    row = store.amounts()[session["price"]]
    name = row["product_name"] or row["display_name"]
    trial_days = session["subscription_data"].get("trial_period_days")
    recurring = f"{_money(price['unit_amount'], price['currency'])} / {price['recurring']['interval']}"
    message = ((session.get("custom_text") or {}).get("submit") or {}).get("message") or ""
    action = f"/checkout/{session['id']}"
    if session["status"] != "open":
        return _page("Checkout", _BANNER + "<div class='card'><h1>This checkout is complete.</h1></div>")
    headline = f"{trial_days}-day free trial" if trial_days else recurring
    then = f"<div class='muted'>Then {html.escape(recurring)}</div>" if trial_days else ""
    cta = "Start trial" if trial_days else "Subscribe"
    cancel = html.escape(device_url(session.get("cancel_url"), host) or "")
    body = (
        _BANNER
        + (_PLACEHOLDER_BANNER if row["amount_source"] == "placeholder" else "")
        + "<div class='card'>"
        f"<div class='muted'>Subscribe to</div><h1>{html.escape(name)}</h1>"
        f"<div class='amount'>{html.escape(headline)}</div>{then}"
        f"<div class='terms'>{html.escape(message)}</div>"
        f"<form method='post' action='{action}/pay'><button class='primary' id='pay'>{cta}</button></form>"
        f"<form method='post' action='{action}/decline'>"
        "<button class='secondary' id='decline'>Simulate a declined card</button></form>"
        + (f"<div class='error'>{html.escape(error)}</div>" if error else "")
        + f"<p class='muted'><a id='back' href='{cancel}'>Back</a></p></div>"
    )
    return _page("Checkout", body)


def redirect_page(target: str, note: str) -> bytes:
    safe = html.escape(target)
    script = f"<script>window.location.replace({json.dumps(target)});</script>"
    return _page("Redirecting", f"{_BANNER}<div class='card'><p>{html.escape(note)}</p><a href='{safe}'>Continue</a></div>{script}")


def portal_page(store: Store, customer_id: str, return_url: str) -> bytes:
    rows = []
    for sub in store.list_subscriptions({"customer": customer_id, "status": "all"}):
        price = sub["items"]["data"][0]["price"]
        name = store.prices.get(price["id"], {}).get("display_name", price["id"])
        ends = time.strftime("%d %b %Y", time.gmtime(sub["current_period_end"]))
        state = sub["status"] + (f", cancels {ends}" if sub["cancel_at_period_end"] else f", renews {ends}")
        action = html.escape(f"/portal/{customer_id}/{sub['id']}")
        query = html.escape(urlencode({"return_url": return_url}))
        if sub["status"] == "canceled":
            button = ""
        elif sub["cancel_at_period_end"]:
            button = f"<form method='post' action='{action}/renew?{query}'><button class='primary'>Renew plan</button></form>"
        else:
            button = f"<form method='post' action='{action}/cancel?{query}'><button class='secondary'>Cancel plan</button></form>"
        rows.append(
            f"<div class='card'><h1>{html.escape(name)}</h1>"
            f"<div class='muted'>{html.escape(_money(price['unit_amount'], price['currency']))} / "
            f"{html.escape(price['recurring']['interval'])} · {html.escape(state)}</div>{button}</div>"
        )
    back = f"<p class='muted'><a href='{html.escape(return_url)}'>Return to Omi</a></p>"
    return _page("Billing", _BANNER + ("".join(rows) or "<div class='card'>No subscriptions.</div>") + back)


class StripeStandIn:
    """Routing and behaviour, independent of the HTTP server so tests can drive it directly."""

    def __init__(self, store: Store, webhooks: WebhookSender, public_url: str):
        self.store = store
        self.webhooks = webhooks
        self.public_url = public_url.rstrip("/")

    # API ---------------------------------------------------------------------------------------------------------

    def api(self, method: str, path: str, params: Mapping[str, Any]) -> dict[str, Any]:
        store = self.store
        parts = [part for part in path.split("/") if part]
        if parts[:1] != ["v1"]:
            raise StripeError(404, f"Unrecognized request URL ({method}: {path})")
        resource = parts[1:]
        match (method, resource):
            case ("GET", ["prices", price_id]):
                return store.price(price_id)
            case ("GET", ["prices"]):
                return _list([store.price(pid) for pid in store.prices], path)
            case ("GET", ["products", product_id]):
                return store.product(product_id)
            case ("POST", ["checkout", "sessions"]):
                return store.create_session(params, self.public_url)
            case ("GET", ["checkout", "sessions", session_id]):
                return store.session(session_id)
            # Search before retrieve: /v1/subscriptions/search is not a subscription named "search".
            case ("GET", ["subscriptions", "search"]):
                return _search(store.search("subscriptions", str(params.get("query") or "")), path)
            case ("GET", ["customers", "search"]):
                return _search(store.search("customers", str(params.get("query") or "")), path)
            case ("GET", ["subscriptions", subscription_id]):
                return store.subscription(subscription_id)
            case ("POST", ["subscriptions", subscription_id]):
                subscription, previous = store.modify_subscription(subscription_id, params)
                if previous:
                    self.webhooks.send_later(build_event("customer.subscription.updated", subscription, previous))
                return subscription
            case ("DELETE", ["subscriptions", subscription_id]):
                subscription = store.cancel_subscription(subscription_id)
                self.webhooks.send_later(build_event("customer.subscription.deleted", subscription))
                return subscription
            case ("GET", ["subscriptions"]):
                return _list(store.list_subscriptions(params), path)
            case ("GET", ["customers", customer_id]):
                return store.customer(customer_id)
            case ("GET", ["customers"]):
                return _list(list(store.data["customers"].values()), path)
            case ("GET", ["subscription_schedules"]) | ("GET", ["promotion_codes"]) | ("GET", ["invoices"]):
                return _list([], path)
            case ("GET", ["payment_methods"]) | ("GET", ["customers", _, "payment_methods"]):
                return _list([], path)
            case ("POST", ["billing_portal", "sessions"]):
                customer_id = str(params.get("customer") or "")
                store.customer(customer_id)
                return_url = str(params.get("return_url") or "")
                return {
                    "id": _new_id("bps"),
                    "object": "billing_portal.session",
                    "customer": customer_id,
                    "livemode": False,
                    "return_url": return_url,
                    "url": f"{self.public_url}/portal/{customer_id}?{urlencode({'return_url': return_url})}",
                }
        log(f"unimplemented {method} {path}")
        raise StripeError(404, f"local-stripe does not implement {method} {path}", code="resource_missing")

    # Hosted pages ------------------------------------------------------------------------------------------------

    def complete_checkout(self, session_id: str) -> tuple[dict[str, Any], bool]:
        """Pay an open session and deliver its events; (session, every event delivered)."""
        session, subscription = self.store.complete_session(session_id)
        delivered = self.webhooks.send(build_event("checkout.session.completed", session))
        delivered = self.webhooks.send(build_event("customer.subscription.created", subscription)) and delivered
        return session, delivered

    def page(self, method: str, path: str, query: Mapping[str, Any], host: str | None) -> tuple[int, bytes]:
        parts = [part for part in path.split("/") if part]
        if len(parts) >= 2 and parts[0] == "checkout":
            session = self.store.session(parts[1])
            if method == "GET" and len(parts) == 2:
                return 200, checkout_page(self.store, session, host=host)
            if method == "POST" and parts[2:] == ["decline"]:
                log(f"checkout {session['id']}: simulated decline")
                return 402, checkout_page(
                    self.store, session, host=host, error="Your card was declined. (Simulated.)"
                )
            if method == "POST" and parts[2:] == ["pay"]:
                session, delivered = self.complete_checkout(session["id"])
                if not delivered:
                    return 502, _page(
                        "Checkout",
                        _BANNER + "<div class='card error'>The subscription was created, but the backend did not "
                        "accept its webhook. Check local-stripe.log and backend.log.</div>",
                    )
                success = str(session.get("success_url") or "").replace("{CHECKOUT_SESSION_ID}", session["id"])
                return 200, redirect_page(device_url(success, host) or "", "Payment complete.")
        if len(parts) >= 2 and parts[0] == "portal":
            customer_id = parts[1]
            self.store.customer(customer_id)
            return_url = device_url(str(query.get("return_url") or ""), host) or ""
            if method == "GET" and len(parts) == 2:
                return 200, portal_page(self.store, customer_id, return_url)
            if method == "POST" and len(parts) == 4 and parts[3] in ("cancel", "renew"):
                if self.store.subscription(parts[2])["customer"] != customer_id:
                    raise _missing("subscription", parts[2])
                subscription, previous = self.store.modify_subscription(
                    parts[2], {"cancel_at_period_end": parts[3] == "cancel"}
                )
                if previous:
                    self.webhooks.send(build_event("customer.subscription.updated", subscription, previous))
                return 200, redirect_page(return_url, "Plan updated.")
        return 404, _page("Not found", _BANNER + "<div class='card'>Not found.</div>")


def make_handler(stand_in: StripeStandIn) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "omi-local-stripe/1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - BaseHTTPRequestHandler signature
            log(f"{self.command} {self.path.split('?', 1)[0]} {args[1] if len(args) > 1 else ''}")

        def _params(self) -> tuple[str, dict[str, Any]]:
            split = urlsplit(self.path)
            pairs = parse_qsl(split.query, keep_blank_values=True)
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                pairs += parse_qsl(self.rfile.read(length).decode(), keep_blank_values=True)
            return split.path, decode_form(pairs)

        def _send(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Request-Id", _new_id("req"))
            self.end_headers()
            self.wfile.write(body)

        def _handle(self) -> None:
            path, params = self._params()
            if path == "/health":
                counts = {key: len(value) for key, value in stand_in.store.data.items()}
                self._send(200, json.dumps({"ok": True, **counts}).encode(), "application/json")
                return
            try:
                if path.startswith("/v1/"):
                    self._send(200, json.dumps(stand_in.api(self.command, path, params)).encode(), "application/json")
                else:
                    status, body = stand_in.page(self.command, path, params, self.headers.get("Host"))
                    self._send(status, body, "text/html; charset=utf-8")
            except StripeError as exc:
                if path.startswith("/v1/"):
                    self._send(exc.status, json.dumps(exc.body()).encode(), "application/json")
                else:
                    self._send(exc.status, _page("Error", _BANNER + f"<div class='card error'>{html.escape(str(exc))}</div>"), "text/html; charset=utf-8")

        do_GET = _handle
        do_POST = _handle
        do_DELETE = _handle

    return Handler


def build(env: Mapping[str, str] | None = None) -> StripeStandIn:
    source = os.environ if env is None else env
    prices = json.loads(source[local_stripe.PRICES_ENV])
    state = source.get(local_stripe.STATE_ENV)
    book = source.get(local_stripe.PRICE_BOOK_ENV)
    store = Store(
        Path(state) if state else None,
        prices,
        cache=local_stripe_prices.cache_path(source),
        book=Path(book) if book else None,
    )
    webhooks = WebhookSender(source[local_stripe.WEBHOOK_URL_ENV], source[local_stripe.WEBHOOK_SECRET_ENV])
    return StripeStandIn(store, webhooks, source[local_stripe.PUBLIC_URL_ENV])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args(argv)
    stand_in = build()
    served = sorted(
        f"{r['plan_id']}/{r['interval']}={r['price_id']} ({r['amount_source']})" for r in stand_in.store.amounts().values()
    )
    log(f"serving {', '.join(served)} on {args.host}:{args.port}; pages at {stand_in.public_url}")
    server = ThreadingHTTPServer((args.host, args.port), make_handler(stand_in))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
