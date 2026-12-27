package gateway

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/gateway/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Resolver is the policy plane: lane configuration, request validation, fallback eligibility
// and prices. It is pure and takes no context; one call returns one immutable plan.
type Resolver interface {
	Chat(body rules.Value, opts ChatOptions) (ChatPlan, *rules.Failure)
	Embedding(body rules.Value) (EmbeddingPlan, *rules.Failure)
	// Price is the cost verdict for one attempt's usage.
	Price(ref ProviderRef, receipt rules.Receipt, status rules.UsageStatus, payer rules.Payer) rules.Priced
	Ready() Readiness
}

// Providers calls a model provider. A fault is the provider's failure, classified; it never
// carries provider text. Each call is one paid attempt.
type Providers interface {
	// Known reports whether a provider is wired at all.
	Known(provider string) bool
	Chat(ctx context.Context, call apix.Call, step Step, cred Credentials, timeout time.Duration) (rules.Value, *rules.ProviderFault)
	Embed(ctx context.Context, call apix.Call, step Step, cred Credentials, timeout time.Duration) (rules.Value, *rules.ProviderFault)
}

// Streams opens an OpenAI-compatible response up to its first complete event.
type Streams interface {
	OpenChat(context.Context, apix.Call, Step, Credentials, time.Duration) (EventStream, *rules.ProviderFault)
}

// EventStream owns a single provider response. Next returns one SSE data field
// (including the terminal [DONE]) or an error on interruption.
type EventStream interface {
	Next() (string, error)
	Close()
}

// Operations stores keyed operations. Every method is fenced by the owner's deletion marker
// and returns *KeyedError for a protocol refusal.
type Operations interface {
	// Claim creates the pending claim under token, or reports what the existing one means.
	Claim(ctx context.Context, call apix.Call, op Operation, token string, canonical []byte) (Claimed, error)
	// Lookup returns the committed result without claiming.
	Lookup(ctx context.Context, call apix.Call, op Operation) (Stored, error)
	// Settle commits the result, the claim state and the attempts' ledger records in one
	// transaction, or marks the claim indeterminate when result is nil or too large to keep.
	// It reports whether the result was committed.
	Settle(ctx context.Context, call apix.Call, op Operation, token string, result *Stored, entries []LedgerEntry) (bool, error)
}

// Ledger records provider attempts for an owner. It never returns an error for an account
// being deleted: that is the delivery account_deleted.
type Ledger interface {
	Record(ctx context.Context, call apix.Call, owner string, entries []LedgerEntry) Delivery
}

// Entropy supplies random identifiers, so tests can fix them.
type Entropy interface {
	// UUID returns a random UUID in canonical text form.
	UUID() string
	// Jitter returns a random number in [0, 1) for the retry backoff.
	Jitter() float64
}

// Observer counts the unit's domain outcomes. Labels are closed types.
type Observer interface {
	// Outcome counts one finished request by route and reason.
	Outcome(route string, reason apix.Reason)
	// Ledger counts the attempts of one ledger write by what became of them.
	Ledger(delivery Delivery, attempts int)
}

// Config is the unit's typed configuration, read once by the binary.
type Config struct {
	// ServiceToken is the bearer token internal callers present; empty refuses every call.
	ServiceToken string
	// AllowedCallers is the parsed LLM_GATEWAY_ALLOWED_CALLERS.
	AllowedCallers []string
	// KeyedEnabled is the idempotency kill switch; KeyedEnvironment is dev, prod or local.
	KeyedEnabled     bool
	KeyedEnvironment string
	// AccountingEnabled is the ledger switch.
	AccountingEnabled bool
	// Lanes and ClientPlatforms are the closed desktop attribution vocabularies.
	Lanes, ClientPlatforms []string
	// BYOKProviders are the providers a forwarded key is read for.
	BYOKProviders []string
	// RejectForwardedKeys prevents managed dispatch when the shell filters credentials.
	RejectForwardedKeys bool
}

// Ports is everything the unit needs from outside.
type Ports struct {
	Resolver   Resolver
	Providers  Providers
	Streams    Streams
	Operations Operations
	Ledger     Ledger
	Entropy    Entropy
	Observer   Observer
	Clock      clock.Clock
}
