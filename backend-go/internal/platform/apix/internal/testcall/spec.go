// Package testcall limits construction of synthetic calls to the apix tree.
// The principal is a type parameter to avoid importing the parent package.
package testcall

// Spec describes the authenticated request to simulate.
type Spec[P any] struct {
	Principal   P
	AudienceUID string
	// IdempotencyKey is the client's Idempotency-Key header; empty means none was sent.
	IdempotencyKey string
	// Unit, Method and Pattern name the route the call pretends to serve.
	Unit, Method, Pattern string
}
