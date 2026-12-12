package apix

import (
	"context"
	"time"
)

// Authenticator verifies one mechanism. It identifies the caller and does nothing else: it
// receives every header and no body, and it writes nothing.
//
// A refusal is an *Error with one of the shell's reasons and the status and detail Python
// gives for that mechanism.
type Authenticator interface {
	Authenticate(ctx context.Context, class AuthClass, in Input) (Principal, *Error)
}

// Authenticators maps each class to its verifier. The binary fills it in; Mount refuses a
// route whose class has none. AuthNone and AuthSignedToken need no entry.
// Policy.OptionalFirebaseAudience uses the AuthFirebaseUser verifier when available.
type Authenticators map[AuthClass]Authenticator

// SignedVerifier is a unit's pure rule for a signed link or token (AuthSignedToken).
type SignedVerifier func(in Input, now time.Time) (Principal, *Error)

// Marker is a tenant's account-deletion marker as read: whether the document exists and its
// raw wipe_status field.
type Marker struct {
	Exists bool
	// Status is the raw field value; it may be missing, empty or not a string.
	Status any
}

// Gate reads a tenant's account-deletion marker. An error means the authority could not be
// read; the shell then refuses the request, it never treats an unreadable marker as absent.
type Gate interface {
	Status(ctx context.Context, tenant string) (Marker, error)
}

// Fence checks a request after the account-deletion gate and before the limiter.
type Fence interface {
	Name() string
	// For is called once per route at Mount. A nil Admit skips the route. An error
	// refuses the mount.
	For(method, pattern string, policy Policy) (Admit, error)
}

// Admit receives every request header and no body. It may change only Principal.Keys.
// On refusal the returned principal is ignored and may be empty.
type Admit func(ctx context.Context, p Principal, in Input) (Principal, *Error)

// Count is what the limiter observed after counting one request.
type Count struct {
	// Current is the number of requests in the window, this one included.
	Current int64
	// TTLSeconds is the window's remaining lifetime.
	TTLSeconds int64
	// Max is the effective maximum for the policy, after the limiter's boost.
	Max int64
	// Shadow is true when the limiter is in log-only mode: a refusal is counted and allowed.
	Shadow bool
}

// Limiter counts one request against the shared counter rl:{limit.Name}:{key}. An error
// means the limiter could not be reached; the route's RateLimit.Outage decides the response.
type Limiter interface {
	Take(ctx context.Context, limit RateLimit, key string) (Count, error)
}
