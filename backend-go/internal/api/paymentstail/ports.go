package paymentstail

import (
	"context"
	"encoding/json"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Ports contains only injected capabilities. All external implementations are absent in production.
type Ports struct {
	Store                                  Store
	Ledger                                 Ledger
	Stripe                                 StripeGateway
	Play                                   PlayBillingClient
	Notify                                 OfferNotifier
	Reminders                              Reminders
	Campaign                               Campaign
	Access                                 Access
	Catalog                                Catalog
	Clock                                  clock.Clock
	ReferralSecret, OwnerPrice, CampaignID string
	// PlayManagementURL includes the configured subscription SKU and package.
	PlayManagementURL string
	Prices            map[string]bool
}

// ProviderError carries only provider-independent, user-safe errors.
type ProviderError struct {
	Status          int
	Detail, Message string
}

func (e *ProviderError) Error() string { return "paymentstail: refused" }

// Client describes the requesting build, never an authority to bill.
type Client struct{ Platform, Build, Version, Region, Distribution string }

// Flags are server-resolved per reader, including eligibility, exclusions and bucketing.
type Flags struct {
	NewAccount, TrialEligible, PlayClient, Prepaid, Owner, Storefront, HideUI, Campaign, Ready, Preview bool
	Currency, Decline, TrialTerms, Placement                                                            string
}

// Access resolves rollout policy and Firebase account age.
type Access interface {
	Resolve(context.Context, apix.Call, Client) (Flags, error)
}

// Account is the minimum fenced billing view used by handlers.
type Account struct {
	Exists, Prepaid, PlayHistory, Referred                   bool
	Customer, Subscription, Provider, Plan, Connect, Default string
	RenewalRevision                                          string
	Period                                                   int64
	PayPal                                                   *PayPal
	Window                                                   Window
	Flags                                                    Flags
}

// PayPal is the stored payout destination.
type PayPal struct {
	Email string `json:"email" firestore:"email"`
	URL   string `json:"paypalme_url" firestore:"paypalme_url"`
}

// Window is a non-renewable new owner quote.
type Window struct {
	Present, Redeemed bool
	Start, End        time.Time
	Source            string
}

// Change contains the only local account fields writable through the payout routes.
type Change struct {
	PayPal           *PayPal
	Default, Connect string
	Auto             bool
}

// Store performs local, deletion-fenced transactions.
type Store interface {
	Account(context.Context, apix.Call) (Account, error)
	Save(context.Context, apix.Call, Change) error
	Open(context.Context, apix.Call, time.Time, string) (Window, error)
	Assign(context.Context, apix.Call, time.Time, Flags, bool) (map[string]string, error)
	Refer(context.Context, apix.Call, time.Time, string) (bool, error)
}

// Receipt is scoped by tenant and operation digest. A lease never replaces provider deduplication.
type Receipt struct {
	Key, Token string
	Result     []byte
	Monthly    bool
}

// Ledger serializes attempts and commits non-secret response receipts.
type Ledger interface {
	Begin(context.Context, apix.Call, string, bool) (Receipt, error)
	ClaimPush(context.Context, apix.Call, string) (Receipt, error)
	FinishPush(context.Context, apix.Call, Receipt, string) error
	Finish(context.Context, apix.Call, Receipt, []byte) error
}

// Order holds validated checkout and plan change inputs.
type Order struct {
	Price     string `json:"price_id"`
	Promotion string `json:"promotion_code"`
	Currency  string `json:"currency"`
	Trial     *int   `json:"trial_days"`
	Now       bool   `json:"switch_now"`
	FirstYear bool   `json:"first_year_offer"`
	Proration *int64 `json:"proration_date"`
	Due       *int64 `json:"expected_amount_due"`
	Amount    int64  `json:"expected_amount"`
	Reason    string `json:"reason"`
	Details   string `json:"reason_details"`
}

// BillingCommand binds the validated request to the current account and provider retry key.
type BillingCommand struct {
	Key     string
	Account Account
	Order   Order
}

// Session is an ephemeral checkout response.
type Session struct {
	URL     string `json:"url,omitempty"`
	ID      string `json:"session_id,omitempty"`
	Status  string `json:"status,omitempty"`
	Message string `json:"message,omitempty"`
	Next    int64  `json:"next_billing_date,omitempty"`
}

// PlanResult describes a confirmed subscription change.
type PlanResult struct {
	Status       string          `json:"status"`
	Message      string          `json:"message"`
	Subscription json.RawMessage `json:"subscription"`
	Days         int             `json:"days_remaining"`
	Schedule     *string         `json:"schedule_id"`
}

// StripeGateway owns catalogue/quote validation, Stripe idempotency and authoritative subscription reconciliation.
type StripeGateway interface {
	Billing
	Connect
	Offers
	StripeEvents
}

// Billing groups subscription operations.
type Billing interface {
	Checkout(context.Context, apix.Call, BillingCommand) (Session, error)
	Upgrade(context.Context, apix.Call, BillingCommand) (PlanResult, error)
	Cancel(context.Context, apix.Call, BillingCommand) (string, error)
	Monthly(context.Context, apix.Call, BillingCommand) error
	Portal(context.Context, apix.Call, BillingCommand) (string, error)
}

// Country is a supported Connect jurisdiction.
type Country struct {
	ID   string `json:"id"`
	Name string `json:"name"`
}

// Link is a short-lived onboarding link.
type Link struct {
	Account string `json:"account_id"`
	URL     string `json:"url"`
}

// AppSubscription is a provider-confirmed candidate for an app purchase.
type AppSubscription struct {
	ID        string `json:"id"`
	Status    string `json:"status"`
	End       *int64 `json:"current_period_end"`
	Scheduled bool   `json:"cancel_at_period_end"`
	Price     string `json:"price_id"`
	Customer  string `json:"customer_id"`
	Owner     string `json:"-"`
	App       string `json:"-"`
	Recorded  bool   `json:"-"`
}

// Connect discovers owned purchases and manages seller onboarding.
type Connect interface {
	Countries(context.Context, apix.Call) ([]Country, error)
	Onboarded(context.Context, apix.Call, string) (bool, error)
	Link(context.Context, apix.Call, string, string, string) (Link, error)
	Purchases(context.Context, apix.Call, string) ([]AppSubscription, error)
	CancelApp(context.Context, apix.Call, string, string) (AppSubscription, error)
}

// Discount holds the terms actually applied by the gateway.
type Discount struct {
	Status   string   `json:"status"`
	Percent  *float64 `json:"percent_off"`
	Amount   *int64   `json:"amount_off"`
	Currency *string  `json:"currency"`
	At       *int64   `json:"applies_at"`
}

// Prepaid is a no-card grant.
type Prepaid struct {
	Status string `json:"status"`
	Plan   string `json:"plan"`
	Ends   int64  `json:"ends_at"`
	Months int    `json:"months"`
}

// Retention holds the renewal terms after acceptance.
type Retention struct {
	Eligible   bool    `json:"eligible"`
	Percent    int     `json:"percent_off"`
	Months     int     `json:"duration_months"`
	Regular    *int64  `json:"regular_amount"`
	Discounted *int64  `json:"discounted_amount"`
	Currency   *string `json:"currency"`
}

// Terms describes the cancel-flow experiment offer.
type Terms struct {
	Experiment string `json:"experiment"`
	Arm        string `json:"arm,omitempty"`
	Offer      string `json:"offer,omitempty"`
	Group      string `json:"group,omitempty"`
	TrialEnd   int64  `json:"trial_end,omitempty"`
	Extension  int    `json:"extension_days,omitempty"`
	First      int64  `json:"first_year_amount,omitempty"`
	Monthly    int64  `json:"monthly_equivalent_amount,omitempty"`
	Renewal    int64  `json:"renewal_amount,omitempty"`
	Charge     int64  `json:"charge_date,omitempty"`
	Currency   string `json:"currency,omitempty"`
}

// Offers must re-evaluate eligibility before applying any offer.
type Offers interface {
	Retain(context.Context, apix.Call, BillingCommand) (Retention, error)
	CancelFlow(context.Context, apix.Call, BillingCommand, bool) (Terms, error)
	Redeem(context.Context, apix.Call, string, string) (Discount, error)
	Prepay(context.Context, apix.Call, string, string) (Prepaid, error)
}

// Evidence comes only from a pure verifier over the original signed bytes.
type Evidence struct{ Owner, ID string }

// StripeEvent is the verified provider object to reconcile against live billing state.
type StripeEvent struct {
	ID      string `json:"id"`
	Type    string `json:"type"`
	Created int64  `json:"created"`
	Data    struct {
		Object   json.RawMessage `json:"object"`
		Previous json.RawMessage `json:"previous_attributes"`
	} `json:"data"`
}

// StripeEvents separates verification from idempotent event handling.
type StripeEvents interface {
	VerifyStripe([]byte, string, bool, time.Time) (Evidence, error)
	ApplyStripe(context.Context, apix.Call, string, StripeEvent) error
}

// Purchase is the authoritative Play verification result.
type Purchase struct {
	Status       string          `json:"status"`
	Subscription json.RawMessage `json:"subscription,omitempty"`
}

// PlayBillingClient checks ownership and handles authenticated Pub/Sub deliveries.
type PlayBillingClient interface {
	VerifyAndBind(context.Context, apix.Call, string, string, string) (Purchase, error)
	Notification(context.Context, apix.Call, string, json.RawMessage) (string, error)
	Reconcile(context.Context, apix.Call) (map[string]int, error)
}

// Reminders reserves a single reminder in a deletion-fenced transaction.
type Reminders interface {
	Due(context.Context, apix.Call, time.Time) ([]string, error)
	Reserve(context.Context, apix.Call, string, time.Time) (bool, error)
}

// Reminder carries the push and deterministic Cloud Tasks identity.
type Reminder struct{ Owner, Key, Title, Body string }

// OfferNotifier is the Cloud Tasks and push dispatch boundary.
type OfferNotifier interface {
	Send(context.Context, apix.Call, Reminder) error
}

// ShopHeaders holds the signature and origin of a Shopify delivery.
type ShopHeaders struct{ MAC, Topic, Shop, WebhookID, EventID string }

// Snapshot is the referral ledger view.
type Snapshot struct {
	ID        string  `json:"campaign_id"`
	Enabled   bool    `json:"enabled"`
	URL       *string `json:"referral_url"`
	Qualified int     `json:"qualified_purchases"`
	Progress  int     `json:"milestone_progress"`
	Earned    int     `json:"earned_months"`
	Claimed   int     `json:"claimed_months"`
	Available int     `json:"claimable_months"`
	Status    string  `json:"reward_status"`
	Reason    *string `json:"reason"`
}

// Campaign is the trusted checkout and reward settlement boundary.
type Campaign interface {
	Snapshot(context.Context, apix.Call, bool) (Snapshot, error)
	Claim(context.Context, apix.Call, string) (Snapshot, error)
	Attribute(context.Context, apix.Call, string, string) (string, error)
	VerifyShop([]byte, ShopHeaders) (Evidence, error)
	Settle(context.Context, apix.Call, string, []byte) (string, error)
}

// Storefront selects a localized catalogue without provisioning a subscription.
type Storefront struct {
	Source, Trigger, Locale, Region string
	Account                         Account
}

// Catalog supplies the versioned storefront view.
type Catalog interface {
	// Revision returns the generated catalog revision without building a storefront.
	Revision() int
	Plans(context.Context, apix.Call, Storefront) (json.RawMessage, error)
}

// Free excludes paid and unknown plans.
func (a Account) Free() bool { return a.Plan == "" || a.Plan == "basic" || a.Plan == "free" }

// Fresh excludes both providers' billing history.
func (a Account) Fresh() bool {
	return a.Exists && a.Free() && a.Customer == "" && a.Subscription == "" && !a.PlayHistory && a.Provider != "play"
}
