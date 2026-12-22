// Package callseal limits construction of synthetic calls to the apix tree.
// The principal is a type parameter to avoid importing the parent package.
package callseal

// Spec describes the authenticated request to simulate.
type Spec[P any] struct {
	Principal   P
	AudienceUID string
	// IdempotencyKey is the client's Idempotency-Key header; empty means none was sent.
	IdempotencyKey string
	// Unit, Method and Pattern name the route the call pretends to serve.
	Unit, Method, Pattern string
}

// Token authorizes a synthetic call. Its zero value grants nothing.
type Token struct{ issued bool }

// Issue is accessible only inside the apix tree.
func Issue() Token { return Token{issued: true} }

// Valid rejects a zero token, even if obtained through type inference.
func (t Token) Valid() bool { return t.issued }
