// Package payments serves the read-only billing, offer and referral routes.
package payments

import (
	"context"
	"errors"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

const (
	platformHeader                = "X-App-Platform"
	versionHeader                 = "X-App-Version"
	regionHeader                  = "X-Omi-Storefront-Region"
	currencyHeader                = "X-Omi-Billing-Currency"
	buildHeader                   = "X-App-Build"
	reasonRead        apix.Reason = "payments_read_failed"
	reasonUnavailable apix.Reason = "payments_unavailable"
	reasonCurrency    apix.Reason = "payments_currency_refused"
	reasonReferral    apix.Reason = "payments_referral_refused"
)

// Account is the billing projection of the authenticated owner's subscription.
type Account struct {
	Plan, ValidPlan, StripeSubscription, StripeCustomer string
	Active, CancelAtPeriodEnd, PlayHistory              bool
	PeriodEnd                                           *int64
}

// Window is the stored offer window. Present distinguishes malformed rows from a miss.
type Window struct {
	Present, Redeemed bool
	Started, Expires  time.Time
}

// Usage is the current UTC month's chat counters.
type Usage struct {
	Questions int64
	Cost      float64
	Reset     int64
}

// Entitlements supplies the payments-specific views of the owner's billing data.
type Entitlements interface {
	Current(context.Context, apix.Call) (Account, error)
	Catalog(context.Context, apix.Call) (Account, error)
	Overage(context.Context, apix.Call) (string, Usage, error)
	NewOwner(context.Context, apix.Call) (Account, Window, error)
}

// Access reads rollout membership and verifies BYOK only on routes using Python's full auth.
type Access interface {
	YearlyArm(context.Context, apix.Call) string
	PlayMember(context.Context, apix.Call) (bool, error)
	CheckBYOK(context.Context, apix.Call, map[string]string) error
}

// Stripe exposes only queries. Preview calculates an invoice without creating one.
type Stripe interface {
	Subscription(context.Context, apix.Call, string, bool, ...string) (Subscription, error)
	ScheduledPrice(context.Context, apix.Call, string) (string, error)
	Price(context.Context, apix.Call, string) (Price, error)
	PriceOptions(context.Context, apix.Call, string, bool) (Price, error)
	Customer(context.Context, apix.Call, string) (Customer, error)
}

// YearlyPricing reads the experiment coupon and calculates an ephemeral invoice quote.
type YearlyPricing interface {
	Coupon(context.Context, apix.Call, string) (Coupon, error)
	Preview(context.Context, apix.Call, PreviewRequest) (Invoice, error)
}

// Ports are the unit's dependencies.
type Ports struct {
	Entitlements  Entitlements
	Access        Access
	Stripe        Stripe
	YearlyPricing YearlyPricing
	Clock         clock.Clock
	Config        Config
	catalog       billingCatalog
}

// Reasons lists the closed set of outcomes emitted by the payments unit.
func Reasons() []apix.Reason {
	return []apix.Reason{reasonRead, reasonUnavailable, reasonCurrency, reasonReferral}
}

// Unit describes the seven Slice 1 routes.
func Unit(p Ports) apix.Unit {
	p.catalog = loadBillingCatalog()
	// Python may provision or migrate subscriptions and records referral activity.
	user := apix.Policy{
		Effect: apix.EffectMutation, Auth: []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, Deletion: apix.GateEnforced,
		Timeout: apix.TimeoutDefault, RateLimit: apix.NoRateLimit(), MaxBodyBytes: apix.BodyNone,
		Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainBilling,
	}
	withHeaders := func(headers ...string) apix.Policy {
		policy := user
		policy.Headers = headers
		return policy
	}
	withBYOK := func(headers ...string) apix.Policy {
		return withHeaders(append(byokHeaders(), headers...)...)
	}
	referral := withBYOK()
	referral.DataDomain = apix.DomainUserProfile
	capture := apix.Policy{
		Effect: apix.EffectMutation, Auth: []apix.AuthClass{apix.AuthNone}, Deletion: apix.GateNone,
		Timeout: apix.TimeoutDefault, RateLimit: apix.NoRateLimit(), MaxBodyBytes: apix.BodyNone,
		Surface: apix.SurfaceOAuth, DataDomain: apix.DomainUserProfile,
	}
	return apix.Unit{Name: "payments", Reasons: Reasons(), Routes: []apix.Route{
		{Method: "GET", Pattern: "/v1/payments/available-plans", Policy: withHeaders(platformHeader, versionHeader, currencyHeader, regionHeader), Handle: apix.Typed(decodeHeaders, p.availablePlans, jsonOutput)},
		{Method: "GET", Pattern: "/v1/payments/overage-info", Policy: user, Handle: apix.Typed(noInput, p.overage, jsonOutput)},
		{Method: "GET", Pattern: "/v1/payments/yearly-switch", Policy: withBYOK(platformHeader, buildHeader), Handle: p.yearlyHandler()},
		{Method: "GET", Pattern: "/v1/payments/new-owner-offer", Policy: withBYOK(platformHeader, regionHeader), Handle: apix.Typed(decodeHeaders, p.newOwnerOffer, jsonOutput)},
		{Method: "GET", Pattern: "/v1/payments/retention-offer", Policy: withBYOK(), Handle: apix.Typed(decodeHeaders, p.retentionOffer, jsonOutput)},
		{Method: "GET", Pattern: "/v1/users/me/referral", Policy: referral, Handle: apix.Typed(decodeHeaders, p.referralLink, jsonOutput)},
		{Method: "GET", Pattern: "/r/{code}", Policy: capture, Handle: apix.Typed(decodeCode, p.captureReferral, output)},
	}}
}

type headers struct {
	platform, version, currency, region, build string
	byok                                       map[string]string
}

func byokHeaders() []string {
	return []string{"X-Byok-Openai", "X-Byok-Anthropic", "X-Byok-Gemini", "X-Byok-Openrouter", "X-Byok-Deepgram"}
}

func decodeHeaders(in apix.Input) (headers, *apix.Error) {
	return requestHeaders(in), nil
}

func requestHeaders(in apix.Input) headers {
	h := headers{platform: in.Header(platformHeader), version: in.Header(versionHeader), currency: in.Header(currencyHeader), region: in.Header(regionHeader), build: in.Header(buildHeader)}
	for _, name := range byokHeaders() {
		if key := in.Header(name); key != "" {
			if h.byok == nil {
				h.byok = make(map[string]string)
			}
			h.byok[strings.ToLower(strings.TrimPrefix(name, "X-Byok-"))] = key
		}
	}
	return h
}

func (p Ports) checkBYOK(ctx context.Context, call apix.Call, h headers) error {
	if len(h.byok) == 0 {
		return nil
	}
	return p.Access.CheckBYOK(ctx, call, h.byok)
}

func noInput(apix.Input) (struct{}, *apix.Error) { return struct{}{}, nil }
func jsonOutput[T any](value T) apix.Output      { return apix.Output{Body: value} }
func output(value apix.Output) apix.Output       { return value }

func refusal(status int, reason apix.Reason, detail string) *apix.Error {
	return &apix.Error{Status: status, Reason: reason, Detail: detail}
}

// ErrOwnerDeleting lets the adapter preserve the shared shell's deletion response.
var ErrOwnerDeleting = errors.New("payments: owner is deleting")

func readFailure(err error, detail string) error {
	if errors.Is(err, ErrOwnerDeleting) {
		return err
	}
	if detail == "" {
		return &apix.Error{Status: 500, Reason: reasonRead, Raw: []byte("Internal Server Error"), Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}
	}
	return refusal(500, reasonRead, detail)
}
