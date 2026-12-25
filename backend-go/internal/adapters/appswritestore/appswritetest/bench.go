// Package appswritetest connects the mutation test harness to the domain store.
package appswritetest

import "github.com/BasedHardware/omi/backend-go/internal/adapters/appswritestore"

// Store is the implementation exercised by API integration tests.
type Store = appswritestore.Store

// Tx is a single emulator transaction.
type Tx = appswritestore.Tx

// Bind adapts the emulator document references to the same path binding as production.
func Bind[R any, T appswritestore.DocumentTx[R]](doc func(string, string, ...string) (R, error), run func(func(T) error) error) func(func(Tx) error) error {
	return appswritestore.Fenced(doc, run)
}
