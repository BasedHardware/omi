"""Configure the frozen Python recorder's payment cases with synthetic inputs."""

import os
import sys

if sys.argv[1:2] == ['_case']:
    from parity.port_goldens import app

    hermetic_app = app._hermetic_app
    request_args = app._request_args
    run_case = app.run_case

    def payments_app(project, stub, blocked, unit):
        if unit == 'payments':
            # Import the e2e environment and activate its network guard before Stripe.
            sys.path.insert(0, str(app.E2E_DIR))
            import conftest  # noqa: F401
            import stripe

            os.environ.update(
                STRIPE_API_KEY='fixture-stripe-read-key',
                STRIPE_UNLIMITED_V2_MONTHLY_PRICE_ID='price_fixture_month',
                STRIPE_UNLIMITED_V2_ANNUAL_PRICE_ID='price_fixture_year',
                NEW_OWNER_OFFER_ENABLED='true',
                NEW_OWNER_OFFER_COUPON_ID='coupon_fixture_new_owner',
                OMI_ENV_STAGE='local',
                OMI_FLAGS_FIRESTORE_PROJECT=project,
                OMI_FLAGS_FIRESTORE_DATABASE='(default)',
                PLAY_ACCOUNT_ID_HMAC_KEY='fixture-play-account-key-0123456789',
                ANDROID_PLAY_BILLING_MIN_BUILD='100',
                ENCRYPTION_SECRET='fixture-referral-secret-0123456789',
                REFERRAL_PUBLIC_BASE_URL='https://omi.example.test',
                STOREFRONT_LOCAL_CURRENCY='android',
                STOREFRONT_LOCAL_CURRENCY_TABLE='{"countries":{"JP":"jpy"},'
                '"currencies":{"jpy":{"monthly":3000,"annual":27000}}}',
            )
            stripe.api_base = stub.url
        return hermetic_app(project, stub, blocked, unit)

    def payments_request_args(when):
        request = request_args(when)
        request['follow_redirects'] = False
        return request

    def payments_case(case, project, emulator_host):
        if case['unit'] == 'payments':
            first_week = case['given'].get('first_week_summary_guarantee')
            if first_week is None:
                os.environ.pop('FIRST_WEEK_SUMMARY_GUARANTEE_ENABLED', None)
            elif isinstance(first_week, bool):
                os.environ['FIRST_WEEK_SUMMARY_GUARANTEE_ENABLED'] = str(first_week).lower()
            else:
                raise ValueError('first_week_summary_guarantee must be a boolean')
            app._request_args = payments_request_args
        return run_case(case, project, emulator_host)

    app._hermetic_app = payments_app
    app.run_case = payments_case
