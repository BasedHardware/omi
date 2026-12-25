// Package paymentstail declares the unmounted D5 billing and referrals HTTP unit.
package paymentstail

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const refused apix.Reason = "paymentstail_refused"

// Reasons lists the closed domain outcomes.
func Reasons() []apix.Reason { return []apix.Reason{refused} }

func userPolicy() apix.Policy {
	return apix.Policy{
		Auth:         []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID},
		Effect:       apix.EffectMutation,
		Deletion:     apix.GateEnforced,
		Surface:      apix.SurfaceFirstPartyApp,
		DataDomain:   apix.DomainBilling,
		MaxBodyBytes: 65536,
		Timeout:      apix.TimeoutDefault,
		RateLimit:    apix.NoRateLimit(),
		Headers:      []string{"X-App-Platform", "X-App-Build", "X-App-Version", "X-Omi-Storefront-Region", "X-Omi-App-Channel"},
	}
}

// Unit declares the entire tail. Nothing in this package constructs provider clients.
func Unit(p Ports) apix.Unit {
	user := userPolicy()
	public := user
	public.Auth = []apix.AuthClass{apix.AuthNone}
	public.Deletion = apix.GateNone
	public.Surface = apix.SurfaceSharedPublic
	public.Effect = apix.EffectPureRead
	public.MaxBodyBytes = apix.BodyNone
	service := public
	service.Auth = []apix.AuthClass{apix.AuthInternalOIDC}
	service.Surface = apix.SurfaceInternalTask
	service.Effect = apix.EffectMutation
	service.MaxBodyBytes = 1 << 20
	signed := user
	signed.Auth = []apix.AuthClass{apix.AuthSignedToken}
	signed.Surface = apix.SurfaceWebhook
	signed.MaxBodyBytes = 2 << 20
	signed.Headers = []string{"Stripe-Signature", "X-Shopify-Hmac-Sha256", "X-Shopify-Topic", "X-Shopify-Shop-Domain", "X-Shopify-Webhook-Id", "X-Shopify-Event-Id"}
	limited := func(name string, maxRequests int, window time.Duration) apix.Policy {
		policy := user
		policy.RateLimit = apix.RateLimit{Name: name, Subject: apix.SubjectUID, Max: maxRequests, Window: window, Outage: apix.OutageAllow}
		return policy
	}
	referral := user
	referral.DataDomain = apix.DomainUserProfile
	shop := signed
	shop.DataDomain = apix.DomainUserProfile
	notification := service
	notification.Surface = apix.SurfaceWebhook
	reconcile := service
	reconcile.Timeout = apix.TimeoutSyncJob
	plans := limited("storefront:plans", 12, time.Minute)
	plans.Auth = []apix.AuthClass{apix.AuthFirebaseUser}
	return apix.Unit{Name: "paymentstail", Reasons: Reasons(), Routes: []apix.Route{
		{Method: "POST", Pattern: "/v1/payments/checkout-session", Policy: user, Handle: p.checkout},
		{Method: "POST", Pattern: "/v1/payments/upgrade-subscription", Policy: user, Handle: p.upgrade},
		{Method: "DELETE", Pattern: "/v1/payments/subscription", Policy: user, Handle: p.cancel},
		{Method: "POST", Pattern: "/v1/stripe/webhook", Policy: signed, Handle: p.stripeEvent, Verify: p.verify("stripeEvent")},
		{Method: "POST", Pattern: "/v1/stripe/connect/webhook", Policy: signed, Handle: p.connectEvent, Verify: p.verify("connectEvent")},
		{Method: "POST", Pattern: "/v1/stripe/connect-accounts", Policy: user, Handle: p.connect},
		{Method: "GET", Pattern: "/v1/stripe/supported-countries", Policy: public, Handle: p.countries},
		{Method: "GET", Pattern: "/v1/stripe/onboarded", Policy: user, Handle: p.onboarded},
		{Method: "POST", Pattern: "/v1/stripe/refresh/{account_id}", Policy: user, Handle: p.refresh},
		{Method: "GET", Pattern: "/v1/stripe/return/{account_id}", Policy: public, Handle: p.returned},
		{Method: "POST", Pattern: "/v1/paypal/payment-details", Policy: user, Handle: p.paypalSave},
		{Method: "GET", Pattern: "/v1/paypal/payment-details", Policy: user, Handle: p.paypalGet},
		{Method: "GET", Pattern: "/v1/payments/success", Policy: public, Handle: p.success},
		{Method: "GET", Pattern: "/v1/payments/cancel", Policy: public, Handle: p.cancelled},
		{Method: "POST", Pattern: "/v1/payments/customer-portal", Policy: user, Handle: p.portal},
		{Method: "GET", Pattern: "/v1/payments/portal-return", Policy: public, Handle: p.portalReturn},
		{Method: "GET", Pattern: "/v1/payment-methods/status", Policy: user, Handle: p.methods},
		{Method: "POST", Pattern: "/v1/payment-methods/default", Policy: user, Handle: p.setMethod},
		{Method: "GET", Pattern: "/v1/apps/{app_id}/subscription", Policy: user, Handle: p.appRead},
		{Method: "DELETE", Pattern: "/v1/apps/{app_id}/subscription", Policy: user, Handle: p.appCancel},
		{Method: "POST", Pattern: "/v1/users/me/referral/claim", Policy: referral, Handle: p.referral},
		{Method: "GET", Pattern: "/v2/users/me/referral/campaign", Policy: referral, Handle: p.snapshot},
		{Method: "POST", Pattern: "/v2/users/me/referral/campaign/claim", Policy: referral, Handle: p.claim},
		{Method: "POST", Pattern: "/v2/users/me/referral/campaign/attribution", Policy: referral, Handle: p.attribute},
		{Method: "POST", Pattern: "/v2/referrals/shopify/webhook", Policy: shop, Handle: p.shopify, Verify: p.verify("shopify")},
		{Method: "POST", Pattern: "/v1/payments/retention-offer", Policy: user, Handle: p.retention},
		{Method: "GET", Pattern: "/v1/payments/cancel-flow-offer", Policy: user, Handle: p.preview},
		{Method: "POST", Pattern: "/v1/payments/cancel-flow-offer", Policy: user, Handle: p.accept},
		{Method: "POST", Pattern: "/v1/payments/new-owner-offer/start", Policy: user, Handle: p.start},
		{Method: "POST", Pattern: "/v1/payments/paywall-decline-offer", Policy: user, Handle: p.decline},
		{Method: "POST", Pattern: "/v1/payments/new-owner-offer/last-call-sweep", Policy: service, Handle: p.sweep},
		{Method: "POST", Pattern: "/v1/payments/payment-issue/monthly-switch", Policy: user, Handle: p.monthly},
		{Method: "POST", Pattern: "/v1/payments/redeem-code", Policy: limited("payments:redeem_code", 10, time.Hour), Handle: p.promo},
		{Method: "POST", Pattern: "/v1/payments/prepaid-code/redeem", Policy: limited("payments:prepaid_code", 10, time.Hour), Handle: p.prepaid},
		{Method: "GET", Pattern: "/v2/payments/plans", Policy: plans, Handle: p.plans},
		{Method: "POST", Pattern: "/v1/payments/play/purchases", Policy: limited("payments:play_verify", 30, time.Hour), Handle: p.purchase},
		{Method: "POST", Pattern: "/v2/internal/play-billing/rtdn", Policy: notification, Handle: p.rtdn},
		{Method: "POST", Pattern: "/v2/internal/play-billing/reconcile", Policy: reconcile, Handle: p.reconcile},
		{Method: "POST", Pattern: "/v1/payments/onboarding-paywall-tests", Policy: user, Handle: p.onboarding},
	}}
}

type object = map[string]any
type output = apix.Output

func fail(status int, detail string) error {
	return &apix.Error{Status: status, Reason: refused, Detail: detail}
}

func unavailable() error { return fail(503, "Billing is unavailable. Please try again.") }

// ErrOwnerDeleting tags a store fence error for the shell to recheck the marker.
var ErrOwnerDeleting = errors.New("paymentstail: owner is deleting")

func result(body any, err error) (output, error) {
	if err == nil {
		return output{Body: body}, nil
	}
	var known *apix.Error
	if errors.As(err, &known) || errors.Is(err, apix.ErrAccountErased) || errors.Is(err, ErrOwnerDeleting) {
		return output{}, err
	}
	if problem, ok := errors.AsType[*ProviderError](err); ok {
		return output{}, fail(problem.Status, problem.Detail)
	}
	return output{}, unavailable()
}

func ok(body any) (output, error) { return output{Body: body}, nil }
func query(in apix.Input, key string) string {
	values := in.Query(key)
	if len(values) == 0 {
		return ""
	}
	return values[len(values)-1]
}

func (p Ports) account(ctx context.Context, c apix.Call, in apix.Input) (Account, error) {
	if p.Store == nil {
		return Account{}, unavailable()
	}
	a, err := p.Store.Account(ctx, c)
	if err != nil {
		return Account{}, err
	}
	if p.Access != nil {
		a.Flags, err = p.Access.Resolve(ctx, c, Client{Platform: in.Header("X-App-Platform"), Build: in.Header("X-App-Build"), Region: in.Header("X-Omi-Storefront-Region"), Version: in.Header("X-App-Version"), Distribution: in.Header("X-Omi-App-Channel")})
	}
	return a, err
}
