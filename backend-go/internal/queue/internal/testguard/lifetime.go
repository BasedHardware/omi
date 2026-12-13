// Package testguard restricts synthetic guard lifetimes to the queue tree.
package testguard

import "sync/atomic"

// Lifetime is closed by test cleanup. Its zero value grants no access.
type Lifetime struct{ open *atomic.Bool }

// New registers the end of a synthetic guard with its owning test.
func New(cleanup func(func())) Lifetime {
	open := new(atomic.Bool)
	open.Store(true)
	cleanup(func() { open.Store(false) })
	return Lifetime{open: open}
}

// Open supplies the queue's guard validity flag.
func (l Lifetime) Open() *atomic.Bool { return l.open }
