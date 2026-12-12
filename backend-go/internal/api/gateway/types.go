// Package gateway is the LLM gateway's HTTP unit: service authentication, the OpenAI-shaped
// embeddings and chat routes, the keyed (idempotent) chat operations and the ledger record
// of every provider attempt. It decides and calls ports; adapters reach providers and
// Firestore. Design: docs/ports/gateway/DESIGN.md.
package gateway

import (
	"sort"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/gateway/rules"
)

// ProviderRef names one provider and the model to call on it.
type ProviderRef struct {
	Provider string
	Model    string
}

// CredentialMode is who pays for a request. The set is closed.
type CredentialMode uint8

// The credential modes.
const (
	// OmiPaid uses the deployment's own provider keys.
	OmiPaid CredentialMode = iota + 1
	// BYOK uses keys the calling service forwarded for the end user.
	BYOK
)

// Credentials are the keys a request may spend. The keys are unexported and have no
// formatter, so they can not reach a log line or an error by accident.
//
// A third source exists in Python (internal key reference) and has no caller; it is not
// ported.
type Credentials struct {
	Mode CredentialMode
	keys map[string]string
}

// ForwardedCredentials builds BYOK credentials from the forwarded provider keys, or
// company-paid credentials when there are none.
func ForwardedCredentials(keys map[string]string) Credentials {
	if len(keys) == 0 {
		return Credentials{Mode: OmiPaid}
	}
	return Credentials{Mode: BYOK, keys: keys}
}

// Source is the credential source text that is part of a keyed request's fingerprint.
func (c Credentials) Source() string {
	if c.Mode == BYOK {
		return "service_forwarded_byok"
	}
	return "omi_managed"
}

// Key returns the forwarded key for a provider.
func (c Credentials) Key(provider string) (string, bool) {
	key, ok := c.keys[provider]
	return key, ok && key != ""
}

// Providers lists the providers a key was forwarded for, sorted.
func (c Credentials) Providers() []string {
	out := make([]string, 0, len(c.keys))
	for provider := range c.keys {
		out = append(out, provider)
	}
	sort.Strings(out)
	return out
}

// fingerprintKeys exposes the forwarded keys to the one place that hashes them.
func (c Credentials) fingerprintKeys() map[string]string { return c.keys }

// Payer is who the ledger says the provider billed.
func (c Credentials) Payer() rules.Payer {
	if c.Mode == BYOK {
		return rules.PayerBYOK
	}
	return rules.PayerOmi
}

// ChatOptions carries authenticated request constraints into policy selection.
type ChatOptions struct {
	Mode                                  CredentialMode
	AttemptCap, BudgetMs, SummaryBudgetMs int
}

// FlexPlan budgets an optional Flex attempt before the ordinary provider step.
type FlexPlan struct {
	Window time.Duration
	Allows func(time.Duration) bool
	After  func(rules.ProviderFault, int, time.Duration, float64) FlexDecision
}

// FlexDecision stops the request unless the policy explicitly permits another call.
type FlexDecision struct {
	Standard, Retry bool
	Wait            time.Duration
}

// Step is one provider to try: where to send, and the finished request to send there. The
// policy plane builds the request; this unit never edits a model parameter.
type Step struct {
	CacheablePrefixTokens int64
	Flex                  *FlexPlan
	Ref                   ProviderRef
	Request               rules.Value
	// TryNextOn lists the failure classes after which the route's next step may be tried.
	TryNextOn []rules.FailureClass
}

// PlanRoute is one route artifact to execute.
type PlanRoute struct {
	ArtifactID string
	Steps      []Step
	// MaxAttempts bounds the tries of each step, at least 1.
	MaxAttempts int
	// Timeout is the budget of the whole request on this plan.
	Timeout time.Duration
	// PaidBy is the route's own credential mode.
	PaidBy CredentialMode
	// AllowsBYOKToOmiFallback marks a misconfigured route: a BYOK request may never fall
	// back to a company key, so such a route is refused.
	AllowsBYOKToOmiFallback bool
}

// ChatPlan is the policy plane's answer for one chat request: what to call, in what order,
// and when a failure may move on. It is one immutable snapshot for the whole request.
type ChatPlan struct {
	LaneID string
	// Model is the lane id the caller asked for; it replaces the provider's model name in
	// the response.
	Model   string
	Serving PlanRoute
	// LastKnownGood is tried once after Serving fails with a class in LKGOn. HasLKG is false
	// when Serving already is the last-known-good route.
	LastKnownGood PlanRoute
	HasLKG        bool
	LKGOn         []rules.FailureClass
	// Stream is true when the caller asked for a streamed response.
	Stream bool
}

// EmbeddingPlan is the policy plane's answer for one embeddings request.
type EmbeddingPlan struct {
	LaneID string
	Route  PlanRoute
}

// Readiness is what GET /ready reports about the loaded configuration.
type Readiness struct {
	Lanes              []string
	RouteArtifactCount int
	MessagesProvider   string
	ChatProvider       string
	WebSearchProvider  string
	// MissingCredential is the detail of the first managed provider that is enabled and
	// has no key, or empty.
	MissingCredential string
}

// Operation identifies one keyed operation's documents.
type Operation struct {
	Owner       string
	ID          string
	Environment string
}

// Stored is a response kept for replay.
type Stored struct {
	Status int
	Body   []byte
}

// Claimed is the result of presenting a key. Replay is set when the key already has a
// committed result; otherwise the caller now holds the claim under Token.
type Claimed struct {
	Token     string
	Replay    Stored
	HasReplay bool
}

// LedgerEntry is one attempt to record, with the invocation it belongs to and its price.
type LedgerEntry struct {
	Invocation rules.Invocation
	Attempt    rules.Attempt
	Priced     rules.Priced
}

// Delivery is what became of a ledger write. The set is closed.
type Delivery string

// The deliveries.
const (
	DeliveryWritten        Delivery = "written"
	DeliveryDuplicate      Delivery = "duplicate"
	DeliveryAccountDeleted Delivery = "account_deleted"
	DeliveryFailed         Delivery = "failed"
	// DeliveryDisabled is the accounting kill switch.
	DeliveryDisabled Delivery = "disabled"
)

// Deliveries lists every delivery.
func Deliveries() []Delivery {
	return []Delivery{
		DeliveryWritten, DeliveryDuplicate, DeliveryAccountDeleted, DeliveryFailed, DeliveryDisabled,
	}
}

// KeyedError is a keyed-protocol refusal from the store: the claim's state, or the owner's
// deletion marker. Any other store error is "store unavailable".
type KeyedError struct{ Code rules.ProtocolCode }

func (e *KeyedError) Error() string { return "gateway: " + string(e.Code) }
