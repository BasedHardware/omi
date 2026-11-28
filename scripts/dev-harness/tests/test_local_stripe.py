"""Default-stack billing: production price identity, the local price book, and the Stripe stand-in.

The service tests run ``local_stripe_service`` on an ephemeral loopback port and
drive it with the backend's own Stripe SDK, the way the backend calls it, plus a
loopback "backend" that verifies webhook signatures with
``stripe.Webhook.construct_event``. Nothing contacts Stripe or production.
"""

from __future__ import annotations

import json
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dev_harness import config, local_finalize, local_stripe, local_stripe_service, safety  # noqa: E402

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
def _clean_env(monkeypatch):
    for name in (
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


def test_default_book_prices_omi_pro_and_leaves_unbooked_plans_unpriced() -> None:
    rows = {(r["plan_id"], r["interval"]): r for r in local_stripe.served_prices(REPO_ROOT, {})}
    assert rows[("unlimited_v2", "month")]["unit_amount"] > 0
    assert rows[("unlimited_v2", "year")]["unit_amount"] > 0
    unbooked = [key for key, row in rows.items() if key[0] != "unlimited_v2"]
    assert all(rows[key]["unit_amount"] is None for key in unbooked)


def _book(tmp_path: Path, plans: dict) -> Path:
    path = tmp_path / "book.json"
    path.write_text(json.dumps({"plans": plans}))
    return path


def test_an_operator_book_outside_the_checkout_replaces_the_default(tmp_path: Path) -> None:
    book = _book(tmp_path, {"plus": {"month": {"unit_amount": 1234, "currency": "usd"}}})
    rows = {(r["plan_id"], r["interval"]): r for r in local_stripe.served_prices(REPO_ROOT, {local_stripe.PRICE_BOOK_ENV: str(book)})}
    assert rows[("plus", "month")]["unit_amount"] == 1234
    assert rows[("unlimited_v2", "month")]["unit_amount"] is None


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
def test_a_malformed_book_stops_dev_up(tmp_path: Path, plans: dict, message: str) -> None:
    with pytest.raises(safety.SafetyError, match=message):
        local_stripe.served_prices(REPO_ROOT, {local_stripe.PRICE_BOOK_ENV: str(_book(tmp_path, plans))})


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
        local_stripe.PRICES_ENV: json.dumps(local_stripe.served_prices(REPO_ROOT, {})),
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


def test_prices_answer_like_stripe_and_an_unpriced_plan_is_resource_missing(stand_in) -> None:
    price = stripe.Price.retrieve(_omi_pro("year").price_id)
    assert (price.currency, price.recurring.interval, price.recurring.interval_count) == ("usd", "year", 1)
    assert type(price.unit_amount) is int and price.unit_amount > 0 and price.livemode is False
    unpriced = next(b for b in local_stripe.production_price_bindings(REPO_ROOT) if b.plan_id != "unlimited_v2")
    with pytest.raises(stripe.error.InvalidRequestError) as raised:
        stripe.Price.retrieve(unpriced.price_id)
    assert raised.value.code == "resource_missing"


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
    reloaded = local_stripe_service.Store(service.store.path, list(service.store.prices.values()))
    assert reloaded.subscription(subscription.id)["cancel_at_period_end"] is True


def test_an_unimplemented_route_is_a_stripe_error_never_a_success(stand_in) -> None:
    with pytest.raises(stripe.error.InvalidRequestError, match="does not implement"):
        stripe.Invoice.upcoming(customer="cus_x")
