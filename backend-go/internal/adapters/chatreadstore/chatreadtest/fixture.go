// Package chatreadtest binds the chat read operations for HTTP integration tests.
package chatreadtest

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/chatreadstore"
)

// Snapshot is a tenant snapshot for an emulator test.
type Snapshot = chatreadstore.Snapshot

// Bind supplies the store implementation to test-only wiring.
func Bind[C context.Context, L chatreadstore.Live, T chatreadstore.TenantTx[Q, R], Q chatreadstore.Scan[Q, F, O, R], F chatreadstore.Filter, O chatreadstore.Order, R chatreadstore.Result](read func(C, L, func(T) error) error) func(C, L, func(Snapshot) error) error {
	return chatreadstore.Bind(read)
}

// Live is the request lifetime accepted by the test reader.
type Live = chatreadstore.Live

// Reader is wired only to emulator clients.
type Reader = chatreadstore.Reader[context.Context, Live]
