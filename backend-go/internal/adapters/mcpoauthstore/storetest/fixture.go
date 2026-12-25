// Package storetest assembles a request-scoped store for emulator tests.
package storetest

import (
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/mcpoauthstore"
)

// Tx exposes the store transaction boundary to test fixtures.
type Tx = mcpoauthstore.Tx

// New starts an isolated test binding for a single request.
func New(uid string, now time.Time) mcpoauthstore.Store {
	return mcpoauthstore.Store{UID: uid, Now: now}
}

// Store exposes the request operations to live tests.
type Store = mcpoauthstore.Store
