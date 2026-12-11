package main

import (
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/apigate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/edgestore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/paymentstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/payments"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

var _ unitFactory = mountPayments

// mountPayments assembles the payments oracle for Captain registration.
func mountPayments(k *Kit) (Mount, error) {
	gate, err := apigate.New(k.Docs, time.Second)
	if err != nil {
		return Mount{}, err
	}
	stripe, err := paymentstore.NewStripe(k.Providers["stripe"], "fixture-stripe-read-key", k.Redis, k.Clock)
	if err != nil {
		return Mount{}, err
	}
	const referralSecret = "fixture-referral-secret-0123456789"
	store := paymentstore.New(k.Docs, k.Clock, paymentstore.Config{RolloutStage: "local"})
	flags := edgestore.NewFlags(edgestore.FlagsConfig{
		Docs: k.Docs, Redis: k.Redis, VersionKey: edgestore.FlagsVersionKey,
	}, k.Clock, k.Log)
	unit := payments.Unit(payments.Ports{
		Entitlements: store, Access: paymentstore.NewAccess(store, flags),
		Stripe: stripe, YearlyPricing: stripe, Clock: k.Clock,
		Config: payments.Config{
			Markup: 1.15, DesktopVersion: "0.11.324", WindowsVersion: "0.0.0", MobileVersion: "1.0.530",
			NewOwnerEnabled: true, NewOwnerCoupon: "coupon_fixture_new_owner",
			Prices:            map[string]payments.PriceIDs{"unlimited_v2": {Monthly: "price_fixture_month", Annual: "price_fixture_year"}},
			RecognizedPrices:  map[string]string{"price_fixture_month": "unlimited_v2", "price_fixture_year": "unlimited_v2"},
			PlayKeyConfigured: true, PlayMinimum: 100,
			ReferralSecret: referralSecret, ReferralBase: "https://omi.example.test",
			CurrencyMode: "android", LocalAmounts: payments.ParseLocalAmounts(
				`{"countries":{"JP":"jpy"},"currencies":{"jpy":{"monthly":3000,"annual":27000}}}`),
		},
	})
	return k.Serve(unit, apitest.Deps{Gate: gate, Limiter: apitest.Unlimited{}}), nil
}
