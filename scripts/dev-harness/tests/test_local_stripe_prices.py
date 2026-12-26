"""``make dev-stripe-prices``: what the Stripe price read asks for, where the key goes, what is cached.

Every test injects the HTTP transport; nothing here opens a socket or reaches Stripe. Amounts in
these tests are synthetic.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dev_harness import cli, local_stripe, local_stripe_prices, safety  # noqa: E402

pytest.importorskip("yaml")

REPO_ROOT = Path(__file__).resolve().parents[3]
HARNESS = REPO_ROOT / "scripts" / "dev-harness"
KEY = "rk_live_" + "Q" * 24  # shaped like a restricted key; not one
NOW = datetime(2026, 11, 28, 12, 0, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch, tmp_path: Path):
    monkeypatch.delenv(local_stripe_prices.READ_KEY_ENV, raising=False)
    monkeypatch.delenv(local_stripe.PRICE_BOOK_ENV, raising=False)
    monkeypatch.setenv(local_stripe_prices.CACHE_ENV, str(tmp_path / "cache" / "stripe-prices.json"))


def _bindings() -> list[local_stripe.PriceBinding]:
    return local_stripe.production_price_bindings(REPO_ROOT)


def _price_body(binding: local_stripe.PriceBinding, **overrides) -> bytes:
    """A Stripe Price as the API returns it with expand[]=product: many fields the cache must drop."""
    price = {
        "id": binding.price_id,
        "object": "price",
        "active": True,
        "currency": binding.currency,
        "livemode": True,
        "lookup_key": None,
        "metadata": {"internal": "do not cache"},
        "nickname": "internal nickname",
        "product": {
            "id": binding.product_id,
            "object": "product",
            "name": f"{binding.display_name} (Stripe)",
            "description": "do not cache",
            "metadata": {"owner": "do not cache"},
        },
        "recurring": {"interval": binding.interval, "interval_count": 1, "usage_type": "licensed"},
        "tax_behavior": "exclusive",
        "type": "recurring",
        "unit_amount": 1111 if binding.interval == "month" else 11110,
        "unit_amount_decimal": "1111",
    }
    price.update(overrides)
    return json.dumps(price).encode()


class _Transport:
    def __init__(self, respond=None):
        self.calls: list[tuple[str, dict]] = []
        self.respond = respond

    def __call__(self, url, headers):
        self.calls.append((url, dict(headers)))
        price_id = urlsplit(url).path.rsplit("/", 1)[-1]
        binding = next(b for b in _bindings() if b.price_id == price_id)
        if self.respond:
            return self.respond(binding)
        return 200, _price_body(binding)


def _run(transport, key=KEY, path: Path | None = None) -> tuple[int, str]:
    out = io.StringIO()
    code = local_stripe_prices.run(REPO_ROOT, key, transport=transport, path=path, now=NOW, out=out)
    return code, out.getvalue()


def test_reads_only_the_declared_prices_one_get_each() -> None:
    transport = _Transport()
    code, _ = _run(transport)
    assert code == 0
    declared = [binding.price_id for binding in _bindings()]
    assert declared  # the overlay's production price settings
    assert [url for url, _ in transport.calls] == [local_stripe_prices.price_url(pid) for pid in declared]
    for (url, _), price_id in zip(transport.calls, declared):
        parts = urlsplit(url)
        assert (parts.scheme, parts.netloc, parts.path) == ("https", "api.stripe.com", f"/v1/prices/{price_id}")
        assert parts.query == "expand%5B%5D=product"


def test_the_key_goes_only_into_the_authorization_header(tmp_path: Path) -> None:
    transport = _Transport()
    path = tmp_path / "out" / "prices.json"
    code, printed = _run(transport, path=path)
    assert code == 0
    for url, headers in transport.calls:
        assert KEY not in url
        assert headers == {"Authorization": f"Bearer {KEY}", "User-Agent": "omi-dev-harness-price-read/1"}
    assert KEY not in path.read_text() and KEY not in printed


def test_the_cache_holds_only_the_allowed_fields_and_the_fetch_time(tmp_path: Path) -> None:
    path = tmp_path / "prices.json"
    assert _run(_Transport(), path=path)[0] == 0
    document = json.loads(path.read_text())
    assert set(document) == {"schema_version", "fetched_at", "prices"}
    assert document["fetched_at"] == "2026-11-28T12:00:00Z"
    for entry, binding in zip(document["prices"], _bindings()):
        assert set(entry) == set(local_stripe_prices.CACHE_FIELDS)
        assert entry == {
            "id": binding.price_id,
            "unit_amount": 1111 if binding.interval == "month" else 11110,
            "currency": binding.currency,
            "interval": binding.interval,
            "product_name": f"{binding.display_name} (Stripe)",
        }
    assert "do not cache" not in path.read_text()


def test_the_default_cache_is_outside_the_checkout_and_honours_xdg(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.delenv(local_stripe_prices.CACHE_ENV)
    assert local_stripe_prices.cache_path({"XDG_CACHE_HOME": str(tmp_path)}) == (
        tmp_path / "omi-dev-harness" / "stripe-prices.json"
    )
    assert local_stripe_prices.cache_path({"HOME": "/home/dev"}) == Path(
        "/home/dev/.cache/omi-dev-harness/stripe-prices.json"
    )
    with pytest.raises(safety.SafetyError, match="outside the repository"):
        local_stripe_prices.write_cache(REPO_ROOT / ".local" / "prices.json", {}, REPO_ROOT)


@pytest.mark.parametrize(
    "respond",
    [
        lambda b: (401, json.dumps({"error": {"type": "invalid_request_error", "message": f"Invalid API key: {KEY}"}}).encode()),
        lambda b: (403, json.dumps({"error": {"message": "key sk_live_abcdef123456 lacks permission"}}).encode()),
    ],
)
def test_stripe_errors_are_redacted_and_write_nothing(tmp_path: Path, respond) -> None:
    path = tmp_path / "prices.json"
    code, printed = _run(_Transport(respond), path=path)
    assert code == 2 and not path.exists()
    assert "HTTP 40" in printed and "[redacted]" in printed
    assert KEY not in printed and "sk_live_abcdef123456" not in printed


def test_a_transport_failure_quoting_the_key_is_redacted(tmp_path: Path) -> None:
    def broken(url, headers):
        raise OSError(f"connection reset while sending {headers['Authorization']}")

    path = tmp_path / "prices.json"
    code, printed = _run(broken, path=path)
    assert code == 2 and not path.exists()
    assert "OSError" in printed and KEY not in printed


@pytest.mark.parametrize(
    "override, failed",
    [
        ({"currency": "jpy"}, "currency"),
        ({"recurring": {"interval": "week"}}, "recurring.interval"),
        ({"unit_amount": 0}, "unit_amount"),
        ({"unit_amount": None}, "unit_amount"),
        ({"product": "prod_only_an_id"}, "product.name"),
        ({"id": "price_someone_else"}, "id"),
    ],
)
def test_an_answer_that_does_not_match_the_catalog_keeps_the_old_cache(tmp_path: Path, override, failed) -> None:
    path = tmp_path / "prices.json"
    assert _run(_Transport(), path=path)[0] == 0
    before = path.read_text()
    first = _bindings()[0].price_id
    transport = _Transport(lambda b: (200, _price_body(b, **override)) if b.price_id == first else (200, _price_body(b)))
    code, printed = _run(transport, path=path)
    assert code == 2 and failed in printed
    assert path.read_text() == before


def test_without_a_key_nothing_is_requested_and_it_says_how(tmp_path: Path) -> None:
    transport = _Transport()
    path = tmp_path / "prices.json"
    code, printed = _run(transport, key=None, path=path)
    assert code == 2 and transport.calls == [] and not path.exists()
    assert local_stripe_prices.FETCH_COMMAND in printed


def test_a_value_that_is_not_a_stripe_key_is_refused_unsent(tmp_path: Path) -> None:
    transport = _Transport()
    code, printed = _run(transport, key="hunter2-not-a-key", path=tmp_path / "p.json")
    assert code == 2 and transport.calls == [] and "hunter2" not in printed


def test_the_real_transport_only_talks_to_stripe_prices_and_never_follows_redirects() -> None:
    with pytest.raises(local_stripe_prices.PriceFetchError):
        local_stripe_prices.https_transport("https://example.com/v1/prices/price_x", {})
    with pytest.raises(local_stripe_prices.PriceFetchError):
        local_stripe_prices.https_transport("https://api.stripe.com/v1/customers", {})
    handler = local_stripe_prices._NoRedirect()
    request = urllib.request.Request(local_stripe_prices.price_url("price_x"), headers={"Authorization": "Bearer x"})
    with pytest.raises(urllib.error.HTTPError):
        handler.redirect_request(request, None, 302, "Found", {}, "https://elsewhere.test/")


# The key never reaches a child process --------------------------------------------------------------------------


def test_child_environments_never_carry_the_key() -> None:
    child = safety.build_child_env({local_stripe_prices.READ_KEY_ENV: KEY, "PATH": "/usr/bin"}, provider_mode="real")
    assert local_stripe_prices.READ_KEY_ENV not in child and KEY not in child.values()
    with pytest.raises(safety.SafetyError):
        safety.build_child_env({}, extra={local_stripe_prices.READ_KEY_ENV: KEY})


def test_the_cli_removes_the_key_from_its_environment_for_every_command(monkeypatch) -> None:
    seen = {}

    def fake_run(repo_root, key, **kwargs):
        seen["key"] = key
        seen["env"] = os.environ.get(local_stripe_prices.READ_KEY_ENV)
        return 0

    monkeypatch.setattr(cli.local_stripe_prices, "run", fake_run)
    monkeypatch.setenv(local_stripe_prices.READ_KEY_ENV, KEY)
    assert cli.main(["stripe-prices"]) == 0
    assert seen == {"key": KEY, "env": None}

    monkeypatch.setattr(cli, "cmd_logs", lambda args: seen.update(logs=(args.read_key, os.environ.get(local_stripe_prices.READ_KEY_ENV))) or 0)
    monkeypatch.setenv(local_stripe_prices.READ_KEY_ENV, KEY)
    assert cli.main(["logs"]) == 0
    assert seen["logs"] == (None, None)


def test_the_cli_reads_the_key_from_stdin(monkeypatch) -> None:
    seen = {}
    monkeypatch.setattr(cli.local_stripe_prices, "run", lambda repo_root, key, **kw: seen.update(key=key) or 0)
    monkeypatch.setattr(sys, "stdin", io.StringIO(KEY + "\n"))
    assert cli.main(["stripe-prices", "--key-stdin"]) == 0
    assert seen["key"] == KEY


def test_every_harness_wrapper_unsets_the_key_and_the_fetch_wrapper_takes_it_first() -> None:
    probe = subprocess.run(
        ["bash", "-c", f'source "{HARNESS / "_source_local_dev_env.sh"}"; echo "${{{local_stripe_prices.READ_KEY_ENV}-unset}}"'],
        env={"PATH": os.environ["PATH"], "HOME": os.environ.get("HOME", "/tmp"), "PROVIDER_MODE": "offline",
             local_stripe_prices.READ_KEY_ENV: KEY},
        capture_output=True,
        text=True,
        check=True,
    )
    assert probe.stdout.strip() == "unset"
    script = (HARNESS / "dev-stripe-prices.sh").read_text().splitlines()
    take = next(i for i, line in enumerate(script) if line.startswith("_omi_price_read_key="))
    unset = script.index(f"unset {local_stripe_prices.READ_KEY_ENV}")
    first_command = next(i for i, line in enumerate(script) if line.startswith(("source ", "cd ", "PYTHON_BIN=")))
    assert take < unset < first_command
    assert script[-1].startswith('printf \'%s\' "$_omi_price_read_key" | ') and script[-1].endswith("--key-stdin")
