//go:build cgo && libopus

// Package opusdectest supplies the native decoder to tests of other adapters.
package opusdectest

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/opusdec"
)

// New returns a fresh mono decoder. Its caller owns Close, just like the production worker.
func New(tb testing.TB, rate int) *opusdec.Opus {
	tb.Helper()
	d, err := opusdec.NewOpus(rate)
	if err != nil {
		tb.Fatal(err)
	}
	return d
}
