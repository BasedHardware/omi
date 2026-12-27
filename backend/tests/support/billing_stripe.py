"""Expose existing legacy resource fakes through the route's Stripe client seam."""

from types import SimpleNamespace

import stripe

from utils import billing_reads


def stub_billing_stripe(monkeypatch):
    def service(resource):
        return SimpleNamespace(
            retrieve=lambda resource_id, params, **_: resource.retrieve(resource_id, **(params or {})),
            list=lambda params, **_: resource.list(**(params or {})),
        )

    def client(timeout, api_key):
        stripe_fake = SimpleNamespace(
            prices=service(stripe.Price),
            customers=service(stripe.Customer),
            subscriptions=service(stripe.Subscription),
            subscription_schedules=service(stripe.SubscriptionSchedule),
            invoices=service(stripe.Invoice),
        )
        return stripe_fake, TimeoutError

    monkeypatch.setattr(stripe, 'api_key', 'sk_test_fixture')
    monkeypatch.setattr(billing_reads, 'bounded_stripe_client', client)


def read_subscription_endpoint(request, uid, x_app_platform=None, x_app_version=None, x_app_build=None):
    import asyncio

    from routers.users import get_user_subscription_endpoint

    return asyncio.run(get_user_subscription_endpoint(request, uid, x_app_platform, x_app_version, x_app_build))
