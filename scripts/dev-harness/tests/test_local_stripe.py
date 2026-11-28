"""Default-stack billing: production price identity, the local price book, and the Stripe stand-in.

The service tests run ``local_stripe_service`` on an ephemeral loopback port and
drive it with the backend's own Stripe SDK, the way the backend calls it, plus a
loopback "backend" that verifies webhook signatures with
``stripe.Webhook.construct_event``. Nothing contacts Stripe or production.
"""

from __future__ import annotations

import dataclasses
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dev_harness import config, local_finalize, local_stripe, local_stripe_prices, local_stripe_service, safety  # noqa: E402

stripe = pytest.importorskip("stripe")
yaml = pytest.importorskip("yaml")

REPO_ROOT = Path(__file__).resolve().parents[3]


def _cfg(tmp_path: Path, provider_mode: str = "offline", backend_port: int = 8000, **kwargs) -> config.HarnessConfig:
    return config.HarnessConfig(
        repo_root=REPO_ROOT,
        instance="default",
        provider_mode=provider_mode,
        layout=safety.layout_for_instance(REPO_ROOT, "default", {"OMI_LOCAL_STATE_ROOT": str(tmp_path / "state")}),
        backend_port=backend_port,
        **kwargs,
    )


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch, tmp_path: Path):
    # Never the developer's real price cache.
    monkeypatch.setenv(local_stripe_prices.CACHE_ENV, str(tmp_path / "cache" / "stripe-prices.json"))
    for name in (
        local_stripe_prices.READ_KEY_ENV,
        local_stripe.ENV,
        local_stripe.PRICE_BOOK_ENV,
        local_stripe.PORT_ENV,
        local_stripe.API_BASE_ENV,
        "OMI_HARNESS_PROFILE",
        "OMI_DEV_HOST",
        "STRIPE_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)


def _overlay_literals() -> dict[str, str]:
    overlay = yaml.safe_load((REPO_ROOT / local_stripe.PROD_OVERLAY).read_text())
    found: dict[str, set[str]] = {}
    local_stripe._overlay_price_values(overlay, found)
    return {name: next(iter(values)) for name, values in found.items()}


def _catalog() -> dict:
    return json.loads((REPO_ROOT / local_stripe.CATALOG).read_text())


# Price identity ---------------------------------------------------------------------------------------------------


def test_price_ids_are_productions_committed_bindings_and_in_the_catalogs_prod_ledger() -> None:
    bindings = local_stripe.production_price_bindings(REPO_ROOT)
    literals = _overlay_literals()
    ledger = {row["price_id"]: row for row in _catalog()["recognized_stripe_prices"] if row["environment"] == "prod"}
    assert bindings
    for binding in bindings:
        assert binding.price_id == literals[binding.env_var]
        assert ledger[binding.price_id]["plan_id"] == binding.plan_id
        assert ledger[binding.price_id]["interval"] == binding.interval
    # The plan every new buyer is sold (plan-catalog.md): both intervals, in USD, under its catalog name.
    omi_pro = {b.interval: b for b in bindings if b.plan_id == "unlimited_v2"}
    assert set(omi_pro) == {"month", "year"}
    assert {b.currency for b in omi_pro.values()} == {"usd"}
    assert {b.display_name for b in omi_pro.values()} == {"Omi Pro"}


def _fake_repo(tmp_path: Path, overlay: dict) -> Path:
    root = tmp_path / "repo"
    (root / local_stripe.PROD_OVERLAY).parent.mkdir(parents=True)
    (root / local_stripe.CATALOG).parent.mkdir(parents=True)
    (root / local_stripe.CATALOG).write_text((REPO_ROOT / local_stripe.CATALOG).read_text())
    (root / local_stripe.PROD_OVERLAY).write_text(yaml.safe_dump(overlay))
    return root


def test_a_binding_the_catalog_does_not_recognize_for_that_plan_stops_dev_up(tmp_path: Path) -> None:
    ledger = _catalog()["recognized_stripe_prices"]
    annual = next(r["price_id"] for r in ledger if r["plan_id"] == "unlimited_v2" and r["interval"] == "year")
    root = _fake_repo(tmp_path, {"env": {"STRIPE_UNLIMITED_V2_MONTHLY_PRICE_ID": {"value": annual}}})
    with pytest.raises(safety.SafetyError, match="not the catalog's prod unlimited_v2/month price"):
        local_stripe.production_price_bindings(root)


def test_a_dev_ledger_price_is_not_production_identity(tmp_path: Path) -> None:
    ledger = _catalog()["recognized_stripe_prices"]
    dev = next(r for r in ledger if r["environment"] == "dev" and r["plan_id"] == "unlimited")
    env_var = "STRIPE_UNLIMITED_MONTHLY_PRICE_ID" if dev["interval"] == "month" else "STRIPE_UNLIMITED_ANNUAL_PRICE_ID"
    root = _fake_repo(tmp_path, {"env": {env_var: {"value": dev["price_id"]}}})
    with pytest.raises(safety.SafetyError, match="not the catalog's prod"):
        local_stripe.production_price_bindings(root)


def test_an_overlay_without_plan_prices_is_refused(tmp_path: Path) -> None:
    root = _fake_repo(tmp_path, {"env": {"LADDER_V1_PLUS_MONTH_PRICE_ID": {"env_var": "X"}}})
    with pytest.raises(safety.SafetyError, match="binds no plan price"):
        local_stripe.production_price_bindings(root)


# Price book -------------------------------------------------------------------------------------------------------


def _cache(path: Path, amounts: dict[str, int], fetched_at: str = "2026-11-28T12:00:00Z") -> Path:
    """A cache as ``make dev-stripe-prices`` writes it, for the given price IDs (synthetic amounts)."""
    rows = {b.price_id: b for b in local_stripe.production_price_bindings(REPO_ROOT)}
    prices = [
        {"id": pid, "unit_amount": amount, "currency": rows[pid].currency, "interval": rows[pid].interval,
         "product_name": f"{rows[pid].display_name} from Stripe"}
        for pid, amount in amounts.items()
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"schema_version": 1, "fetched_at": fetched_at, "prices": prices}))
    return path


def _cache_path() -> Path:
    return local_stripe_prices.cache_path()


def test_without_a_fetch_every_price_is_a_flagged_placeholder_and_status_says_how(tmp_path: Path) -> None:
    rows = local_stripe.served_prices(REPO_ROOT)
    assert rows and {r["amount_source"] for r in rows} == {"placeholder"}
    assert all(r["unit_amount"] == local_stripe.PLACEHOLDER_AMOUNTS[r["interval"]] for r in rows)
    status = local_stripe.status_line(_cfg(tmp_path))
    assert "amounts: not fetched" in status and "PLACEHOLDER" in status
    assert local_stripe_prices.FETCH_COMMAND in status
    # The stack still composes and starts.
    assert local_stripe.service_env(_cfg(tmp_path))[local_stripe_prices.CACHE_ENV] == str(_cache_path())


def test_fetched_amounts_are_served_and_status_names_the_fetch_time(tmp_path: Path) -> None:
    omi_pro = {b.price_id: 1000 + i for i, b in enumerate(local_stripe.production_price_bindings(REPO_ROOT))
               if b.plan_id == "unlimited_v2"}
    _cache(_cache_path(), omi_pro)
    rows = {r["price_id"]: r for r in local_stripe.served_prices(REPO_ROOT)}
    for pid, amount in omi_pro.items():
        assert (rows[pid]["unit_amount"], rows[pid]["amount_source"]) == (amount, "stripe")
        assert rows[pid]["product_name"] == "Omi Pro from Stripe"
    assert {r["amount_source"] for pid, r in rows.items() if pid not in omi_pro} == {"placeholder"}
    status = local_stripe.status_line(_cfg(tmp_path))
    assert "amounts: Stripe, fetched 2026-11-28T12:00:00Z" in status and "PLACEHOLDER" in status


def test_a_cache_that_disagrees_with_the_catalog_stops_dev_up() -> None:
    binding = local_stripe.production_price_bindings(REPO_ROOT)[0]
    path = _cache(_cache_path(), {binding.price_id: 500})
    document = json.loads(path.read_text())
    document["prices"][0]["interval"] = "year" if binding.interval == "month" else "month"
    path.write_text(json.dumps(document))
    with pytest.raises(safety.SafetyError, match="fetch again"):
        local_stripe.served_prices(REPO_ROOT)
    path.write_text(json.dumps({"schema_version": 1, "fetched_at": "x", "prices": [{"id": binding.price_id}]}))
    with pytest.raises(safety.SafetyError, match="malformed entry"):
        local_stripe.served_prices(REPO_ROOT)


def _book(tmp_path: Path, plans: dict) -> Path:
    path = tmp_path / "book.json"
    path.write_text(json.dumps({"plans": plans}))
    return path


def test_an_explicit_book_overrides_the_cache(tmp_path: Path, monkeypatch) -> None:
    _cache(_cache_path(), {b.price_id: 777 for b in local_stripe.production_price_bindings(REPO_ROOT)})
    monkeypatch.setenv(local_stripe.PRICE_BOOK_ENV, str(_book(tmp_path, {"plus": {"month": {"unit_amount": 1234, "currency": "usd"}}})))
    rows = {(r["plan_id"], r["interval"]): r for r in local_stripe.served_prices(REPO_ROOT)}
    assert (rows[("plus", "month")]["unit_amount"], rows[("plus", "month")]["amount_source"]) == (1234, "book")
    assert rows[("unlimited_v2", "month")]["amount_source"] == "placeholder"
    assert f"amounts: {local_stripe.PRICE_BOOK_ENV}" in local_stripe.status_line(_cfg(tmp_path))


@pytest.mark.parametrize(
    "plans, message",
    [
        ({"unlimited_v2": {"month": {"unit_amount": 0, "currency": "usd"}}}, "positive integer"),
        ({"unlimited_v2": {"month": {"unit_amount": 29.99, "currency": "usd"}}}, "positive integer"),
        ({"unlimited_v2": {"week": {"unit_amount": 100, "currency": "usd"}}}, "positive integer"),
        ({"unlimited_v2": {"month": {"unit_amount": 100}}}, "currency code"),
        ({"unlimited_v2": {"month": {"unit_amount": 100, "currency": "jpy"}}}, "catalog sells it in usd"),
    ],
)
def test_a_malformed_book_stops_dev_up(tmp_path: Path, plans: dict, message: str, monkeypatch) -> None:
    monkeypatch.setenv(local_stripe.PRICE_BOOK_ENV, str(_book(tmp_path, plans)))
    with pytest.raises(safety.SafetyError, match=message):
        local_stripe.served_prices(REPO_ROOT)


# Composition ------------------------------------------------------------------------------------------------------


def test_backend_gets_production_price_settings_and_only_placeholders(tmp_path: Path) -> None:
    env = local_finalize.backend_env(_cfg(tmp_path, backend_port=12000))
    literals = _overlay_literals()
    for binding in local_stripe.production_price_bindings(REPO_ROOT):
        assert env[binding.env_var] == literals[binding.env_var]
    assert env["STRIPE_API_KEY"] == local_stripe.API_KEY
    assert env["STRIPE_WEBHOOK_SECRET"] == local_stripe.WEBHOOK_SECRET
    assert env[local_stripe.API_BASE_ENV] == "http://127.0.0.1:12006"


def test_off_switch_and_prod_parity_leave_the_backend_without_stripe(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv(local_stripe.ENV, "off")
    env = local_finalize.backend_env(_cfg(tmp_path))
    assert "STRIPE_API_KEY" not in env and local_stripe.API_BASE_ENV not in env
    assert local_stripe.status_line(_cfg(tmp_path)) is None
    monkeypatch.delenv(local_stripe.ENV)
    monkeypatch.setenv("OMI_HARNESS_PROFILE", "prod-parity")
    assert not local_stripe.enabled()


def test_service_env_is_admitted_in_offline_mode_and_addresses_the_phone(tmp_path: Path) -> None:
    cfg = _cfg(tmp_path, backend_port=12000, dev_advertise_host="192.168.1.20", dev_bind_host="0.0.0.0")
    env = local_stripe.service_env(cfg)
    assert env[local_stripe.WEBHOOK_URL_ENV] == "http://127.0.0.1:12000/v1/stripe/webhook"
    assert env[local_stripe.PUBLIC_URL_ENV] == "http://192.168.1.20:12006"
    assert env[local_stripe.WEBHOOK_SECRET_ENV] == local_stripe.WEBHOOK_SECRET
    assert "STRIPE_API_KEY" not in env
    assert local_stripe.command(cfg)[-4:] == ["--host", "0.0.0.0", "--port", "12006"]


def test_install_sdk_refuses_a_remote_base_or_a_real_key() -> None:
    with pytest.raises(safety.SafetyError, match="loopback"):
        local_stripe.install_sdk({local_stripe.API_BASE_ENV: "https://api.stripe.com", "STRIPE_API_KEY": local_stripe.API_KEY})
    with pytest.raises(safety.SafetyError, match="placeholder"):
        local_stripe.install_sdk({local_stripe.API_BASE_ENV: "http://127.0.0.1:1", "STRIPE_API_KEY": "sk_test_real"})
    assert local_stripe.install_sdk({}) is None


# Wire helpers -----------------------------------------------------------------------------------------------------


def test_decode_form_reads_stripes_bracket_encoding() -> None:
    pairs = [
        ("line_items[0][price]", "price_x"),
        ("line_items[0][quantity]", "1"),
        ("payment_method_types[0]", "card"),
        ("subscription_data[metadata][uid]", "alice"),
        ("subscription_data[trial_period_days]", "7"),
        ("mode", "subscription"),
    ]
    assert local_stripe_service.decode_form(pairs) == {
        "line_items": [{"price": "price_x", "quantity": "1"}],
        "payment_method_types": ["card"],
        "subscription_data": {"metadata": {"uid": "alice"}, "trial_period_days": "7"},
        "mode": "subscription",
    }


def test_device_url_readdresses_only_loopback_targets() -> None:
    target = "http://127.0.0.1:8000/v1/payments/success?session_id=cs_1"
    assert local_stripe_service.device_url(target, "192.168.1.20:8006") == (
        "http://192.168.1.20:8000/v1/payments/success?session_id=cs_1"
    )
    assert local_stripe_service.device_url("https://example.test/x", "192.168.1.20:8006") == "https://example.test/x"
    assert local_stripe_service.device_url(target, None) == target


# The service, driven by the Stripe SDK ----------------------------------------------------------------------------


class _Backend:
    """A loopback webhook receiver that verifies each delivery the way the backend does."""

    def __init__(self) -> None:
        self.events: list[dict] = []
        self.rejected = 0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def do_POST(self) -> None:
                payload = self.rfile.read(int(self.headers["Content-Length"]))
                try:
                    stripe.Webhook.construct_event(payload, self.headers["Stripe-Signature"], local_stripe.WEBHOOK_SECRET)
                except stripe.error.SignatureVerificationError:
                    outer.rejected += 1
                    self.send_response(400)
                    self.end_headers()
                    return
                outer.events.append(json.loads(payload))
                self.send_response(200)
                self.end_headers()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/v1/stripe/webhook"

    def wait_for(self, count: int) -> list[str]:
        deadline = time.time() + 5
        while len(self.events) < count and time.time() < deadline:
            time.sleep(0.05)
        return [event["type"] for event in self.events]


@pytest.fixture()
def stand_in(tmp_path: Path):
    backend = _Backend()
    env = {
        local_stripe.PRICES_ENV: json.dumps(
            [dataclasses.asdict(b) for b in local_stripe.production_price_bindings(REPO_ROOT)]
        ),
        local_stripe_prices.CACHE_ENV: str(_cache(tmp_path / "cache.json", {_omi_pro("month").price_id: 1111,
                                                                            _omi_pro("year").price_id: 11110})),
        local_stripe.STATE_ENV: str(tmp_path / "stripe" / "state.json"),
        local_stripe.WEBHOOK_URL_ENV: backend.url,
        local_stripe.WEBHOOK_SECRET_ENV: local_stripe.WEBHOOK_SECRET,
        local_stripe.PUBLIC_URL_ENV: "http://192.168.1.20:0",
    }
    service = local_stripe_service.build(env)
    server = ThreadingHTTPServer(("127.0.0.1", 0), local_stripe_service.make_handler(service))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    saved = (stripe.api_key, stripe.api_base, stripe.max_network_retries)
    local_stripe.install_sdk({local_stripe.API_BASE_ENV: base, "STRIPE_API_KEY": local_stripe.API_KEY})
    try:
        yield base, service, backend
    finally:
        stripe.api_key, stripe.api_base, stripe.max_network_retries = saved
        server.shutdown()
        backend.server.shutdown()


def _post(url: str, host: str) -> tuple[int, str]:
    request = urllib.request.Request(url, data=b"", method="POST", headers={"Host": host})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode()


def _omi_pro(interval: str) -> local_stripe.PriceBinding:
    return next(
        b for b in local_stripe.production_price_bindings(REPO_ROOT) if b.plan_id == "unlimited_v2" and b.interval == interval
    )


def test_prices_answer_like_stripe_from_the_cache_and_follow_a_new_fetch(stand_in, tmp_path: Path) -> None:
    _base, service, _backend = stand_in
    price = stripe.Price.retrieve(_omi_pro("year").price_id)
    assert (price.currency, price.recurring.interval, price.recurring.interval_count) == ("usd", "year", 1)
    assert price.unit_amount == 11110 and price.livemode is False
    assert stripe.Product.retrieve(price.product).name == "Omi Pro from Stripe"
    # An unfetched plan answers its placeholder, never resource_missing and never a made-up price.
    unfetched = next(b for b in local_stripe.production_price_bindings(REPO_ROOT) if b.plan_id != "unlimited_v2")
    assert stripe.Price.retrieve(unfetched.price_id).unit_amount == local_stripe.PLACEHOLDER_AMOUNTS[unfetched.interval]
    # A fetch while the stand-in runs is used on the next request.
    _cache(service.store.cache, {_omi_pro("month").price_id: 2222, _omi_pro("year").price_id: 22220})
    assert stripe.Price.retrieve(_omi_pro("year").price_id).unit_amount == 22220


def test_the_checkout_page_flags_placeholder_amounts(stand_in) -> None:
    base, _service, _backend = stand_in
    unfetched = next(b for b in local_stripe.production_price_bindings(REPO_ROOT) if b.plan_id != "unlimited_v2")
    session = stripe.checkout.Session.create(
        line_items=[{"price": unfetched.price_id, "quantity": 1}], mode="subscription",
        success_url="http://127.0.0.1:8000/s", cancel_url="http://127.0.0.1:8000/c",
    )
    with urllib.request.urlopen(f"{base}{session.url.split(':0', 1)[1]}", timeout=10) as response:
        page = response.read().decode()
    assert "Prices not fetched" in page and "make dev-stripe-prices" in page
    fetched = stripe.checkout.Session.create(
        line_items=[{"price": _omi_pro("month").price_id, "quantity": 1}], mode="subscription",
        success_url="http://127.0.0.1:8000/s", cancel_url="http://127.0.0.1:8000/c",
    )
    with urllib.request.urlopen(f"{base}{fetched.url.split(':0', 1)[1]}", timeout=10) as response:
        page = response.read().decode()
    assert "Prices not fetched" not in page and "Omi Pro from Stripe" in page


def test_trial_checkout_grants_through_signed_webhooks_before_returning_to_the_app(stand_in) -> None:
    base, service, backend = stand_in
    price_id = _omi_pro("year").price_id
    session = stripe.checkout.Session.create(
        client_reference_id="alice",
        line_items=[{"price": price_id, "quantity": 1}],
        mode="subscription",
        currency="usd",
        success_url="http://127.0.0.1:8000/v1/payments/success?session_id={CHECKOUT_SESSION_ID}",
        cancel_url="http://127.0.0.1:8000/v1/payments/cancel",
        metadata={"uid": "alice", "sub_type": "unlimited"},
        subscription_data={"metadata": {"uid": "alice", "sub_type": "unlimited"}, "trial_period_days": 7},
        custom_text={"submit": {"message": "No charge today."}},
        idempotency_key="test-key",
    )
    assert session.url.startswith("http://192.168.1.20:0/checkout/cs_test_local")
    path = session.url.split(":0", 1)[1]
    request = urllib.request.Request(f"{base}{path}", headers={"Host": "192.168.1.20:8006"})
    with urllib.request.urlopen(request, timeout=10) as response:
        page = response.read().decode()
    assert "7-day free trial" in page and "No charge today." in page and "no money moves" in page
    # Back returns to the backend's cancel route on the address the phone uses, not loopback.
    assert "href='http://192.168.1.20:8000/v1/payments/cancel'" in page and "127.0.0.1" not in page

    status, declined = _post(f"{base}{path}/decline", "192.168.1.20:8006")
    assert status == 402 and "declined" in declined and backend.events == []

    status, done = _post(f"{base}{path}/pay", "192.168.1.20:8006")
    assert status == 200
    # Both events are delivered and verified before the browser is sent back to the app.
    assert [event["type"] for event in backend.events] == ["checkout.session.completed", "customer.subscription.created"]
    assert backend.rejected == 0
    assert f"http://192.168.1.20:8000/v1/payments/success?session_id={session.id}" in done

    completed = backend.events[0]["data"]["object"]
    assert completed["client_reference_id"] == "alice" and completed["status"] == "complete"
    subscription = stripe.Subscription.retrieve(completed["subscription"])
    assert subscription.status == "trialing" and subscription.customer == completed["customer"]
    assert subscription["items"]["data"][0]["price"]["id"] == price_id
    assert abs(subscription.trial_end - (time.time() + 7 * 86400)) < 60
    assert subscription.current_period_end == subscription.trial_end
    assert subscription.metadata["uid"] == "alice"

    status, _ = _post(f"{base}{path}/pay", "192.168.1.20:8006")
    assert status == 400  # a completed session cannot be paid twice

    # The backend's own cancel call: Stripe answers, then delivers the update.
    stripe.Subscription.modify(subscription.id, cancel_at_period_end=True)
    assert backend.wait_for(3)[-1] == "customer.subscription.updated"
    assert backend.events[-1]["data"]["previous_attributes"] == {"cancel_at_period_end": False}
    listed = stripe.Subscription.list(customer=subscription.customer, status="trialing", limit=10)
    assert [s.id for s in listed.data] == [subscription.id]

    # State survives a restart of the stand-in.
    reloaded = local_stripe_service.Store(service.store.path, list(service.store.prices.values()), cache=service.store.cache)
    assert reloaded.subscription(subscription.id)["cancel_at_period_end"] is True


def test_an_unimplemented_route_is_a_stripe_error_never_a_success(stand_in) -> None:
    with pytest.raises(stripe.error.InvalidRequestError, match="does not implement"):
        stripe.Invoice.upcoming(customer="cus_x")


# Backend calls beyond checkout ------------------------------------------------------------------------------------

BACKEND_PYTHON = REPO_ROOT / "backend" / ".venv" / "bin" / "python"


def _subscribe(service, uid: str, price_id: str, *, trial_days: int | None = None, **metadata) -> dict:
    """A completed Checkout for ``uid``: the subscription the stand-in now holds."""
    subscription_data: dict = {"metadata": {"uid": uid, **metadata}}
    if trial_days:
        subscription_data["trial_period_days"] = trial_days
    session = stripe.checkout.Session.create(
        client_reference_id=uid,
        line_items=[{"price": price_id, "quantity": 1}],
        mode="subscription",
        success_url="http://127.0.0.1:8000/s",
        cancel_url="http://127.0.0.1:8000/c",
        subscription_data=subscription_data,
    )
    completed, _ = service.complete_checkout(session.id)
    return service.store.subscription(completed["subscription"])


def test_subscription_search_answers_the_backends_uid_query_in_stripes_shape(stand_in) -> None:
    _base, service, _backend = stand_in
    pro = _subscribe(service, "alice", _omi_pro("month").price_id)
    app = _subscribe(service, "alice", _omi_pro("month").price_id, app_id="app_1")
    _subscribe(service, "bob", _omi_pro("month").price_id)

    found = stripe.Subscription.search(query="metadata['uid']:'alice'")
    assert found.object == "search_result" and found.has_more is False
    assert sorted(s.id for s in found.auto_paging_iter()) == sorted([pro["id"], app["id"]])
    assert stripe.Subscription.search(query="metadata['uid']:'nobody'").data == []
    both = stripe.Subscription.search(query="metadata['uid']:'alice' AND metadata['app_id']:'app_1'")
    assert [s.id for s in both.data] == [app["id"]]
    assert [s.id for s in stripe.Subscription.search(query=f"customer:'{pro['customer']}' AND status:'active'").data] == [
        pro["id"]
    ]
    with pytest.raises(stripe.error.InvalidRequestError, match="AND only"):
        stripe.Subscription.search(query="metadata['uid']:'alice' OR metadata['uid']:'bob'")
    customers = stripe.Customer.search(query="metadata['uid']:'bob'")
    assert [c.metadata["uid"] for c in customers.data] == ["bob"]


def _deletion_billing(base: str, uid: str, stored_subscription_id: str | None) -> subprocess.CompletedProcess:
    """The backend's own account-deletion billing step, run against the stand-in like the local backend runs it."""
    script = (
        "import sys\n"
        "from dev_harness import local_stripe\n"
        "local_stripe.install_sdk()\n"
        "import services.users.account_deletion as ad\n"
        "stored = sys.argv[2] or None\n"
        "row = type('Row', (), {'stripe_subscription_id': stored})()\n"
        "ad.users_db.get_existing_user_subscription = lambda uid: row if stored else None\n"
        "ad._cancel_stripe_for_account_deletion(sys.argv[1])\n"
        "print('billing-step-ok')\n"
    )
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", "/tmp"),
        "PYTHONPATH": f"{REPO_ROOT / 'backend'}{os.pathsep}{REPO_ROOT / 'scripts' / 'dev-harness'}",
        "STRIPE_API_KEY": local_stripe.API_KEY,
        local_stripe.API_BASE_ENV: base,
        # What the harness hands the backend; Firestore is never reached (the stored row is injected).
        "ENCRYPTION_SECRET": "omi_local_dev_harness_32_byte_test_secret_not_prod",
        "FIREBASE_PROJECT_ID": "demo-omi-local",
        "GOOGLE_CLOUD_PROJECT": "demo-omi-local",
        "FIRESTORE_EMULATOR_HOST": "127.0.0.1:1",
    }
    return subprocess.run(
        [str(BACKEND_PYTHON), "-c", script, uid, stored_subscription_id or ""],
        cwd=REPO_ROOT / "backend",
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )


@pytest.mark.skipif(not BACKEND_PYTHON.is_file(), reason="needs the backend venv (make setup)")
def test_the_backends_account_deletion_billing_step_succeeds_against_the_stand_in(stand_in) -> None:
    base, service, _backend = stand_in
    # A user who never bought: the step searched /v1/subscriptions/search and used to fail on a 404.
    never_bought = _deletion_billing(base, "never-bought", None)
    assert never_bought.returncode == 0, never_bought.stderr[-2000:]
    assert "billing-step-ok" in never_bought.stdout

    # A Pro subscriber with an app subscription: both are cancelled at once.
    pro = _subscribe(service, "dora", _omi_pro("month").price_id, trial_days=7)
    app = _subscribe(service, "dora", _omi_pro("month").price_id, app_id="app_1")
    result = _deletion_billing(base, "dora", pro["id"])
    assert result.returncode == 0, result.stderr[-2000:]
    assert service.store.subscription(pro["id"])["status"] == "canceled"
    assert service.store.subscription(app["id"])["status"] == "canceled"


def _modify_like_the_backends_trial_interval_change(subscription: dict, price_id: str, uid: str):
    """backend/routers/payment.py's in-trial interval change, parameter for parameter."""
    return stripe.Subscription.modify(
        subscription["id"],
        items=[{"id": subscription["items"]["data"][0]["id"], "price": price_id}],
        proration_behavior="none",
        payment_behavior="error_if_incomplete",
        trial_end=subscription["trial_end"],
        metadata={"uid": uid, "upgrade_type": "unlimited_v2_year"},
        idempotency_key=f"omi-trial-interval-{subscription['id']}-None-{price_id}-{subscription['trial_end']}",
    )


def test_a_trial_interval_change_moves_the_price_keeps_the_trial_and_tells_the_backend(stand_in) -> None:
    _base, service, backend = stand_in
    monthly = _subscribe(service, "erin", _omi_pro("month").price_id, trial_days=7)
    delivered = len(backend.events)

    updated = _modify_like_the_backends_trial_interval_change(monthly, _omi_pro("year").price_id, "erin")

    item = updated["items"]["data"][0]
    assert item["price"]["id"] == _omi_pro("year").price_id and item["price"]["recurring"]["interval"] == "year"
    assert updated.status == "trialing" and updated.trial_end == monthly["trial_end"]
    assert updated.current_period_end == monthly["trial_end"], "the annual period starts when the trial ends"
    assert service.store.subscription(monthly["id"])["items"]["data"][0]["price"]["id"] == _omi_pro("year").price_id
    assert backend.wait_for(delivered + 1)[-1] == "customer.subscription.updated"
    previous = backend.events[-1]["data"]["previous_attributes"]
    assert previous["items"]["data"][0]["price"]["id"] == _omi_pro("month").price_id


def test_an_interval_change_outside_a_trial_restarts_the_period_at_the_new_interval(stand_in) -> None:
    _base, service, _backend = stand_in
    monthly = _subscribe(service, "fred", _omi_pro("month").price_id)
    updated = stripe.Subscription.modify(
        monthly["id"],
        items=[{"id": monthly["items"]["data"][0]["id"], "price": _omi_pro("year").price_id}],
        proration_behavior="always_invoice",
        payment_behavior="error_if_incomplete",
        metadata={"uid": "fred", "sub_type": "unlimited_v2"},
    )
    assert updated.status == "active"
    assert abs(updated.current_period_end - (time.time() + 365 * 86400)) < 60


@pytest.mark.parametrize(
    "params, param",
    [
        ({"discounts": [{"promotion_code": "promo_x"}]}, "discounts"),
        ({"items": [{"id": "si_someone_else", "price": "PRICE"}]}, "items[0][id]"),
        ({"items": [{"id": "ITEM", "price": "price_not_in_the_catalog"}]}, "items[0][price]"),
        ({"trial_end": 1}, "trial_end"),
    ],
)
def test_an_unmodelled_update_is_a_400_that_changes_nothing(stand_in, params: dict, param: str) -> None:
    _base, service, backend = stand_in
    subscription = _subscribe(service, "gail", _omi_pro("month").price_id, trial_days=7)
    item_id = subscription["items"]["data"][0]["id"]
    params = json.loads(
        json.dumps(params).replace('"ITEM"', json.dumps(item_id)).replace('"PRICE"', json.dumps(_omi_pro("year").price_id))
    )
    before = json.dumps(service.store.subscription(subscription["id"]), sort_keys=True)
    delivered = len(backend.events)
    with pytest.raises(stripe.error.InvalidRequestError) as raised:
        stripe.Subscription.modify(subscription["id"], metadata={"uid": "changed"}, **params)
    assert raised.value.param == param
    assert json.dumps(service.store.subscription(subscription["id"]), sort_keys=True) == before
    time.sleep(0.5)
    assert len(backend.events) == delivered
