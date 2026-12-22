// Package storetest exposes the records contract with string document paths
// for emulator tests in HTTP units that cannot import the store directly.
package storetest

import (
	"errors"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/transcribehttpstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Tx is a transaction over emulator paths.
type Tx = transcribehttpstore.Tx[string]

// Bind constructs the production records implementation for a test owner.
func Bind(owner string) transcribehttpstore.Store[string] {
	return transcribehttpstore.Store[string]{Owner: owner, Clock: clock.System{}, Doc: func(collection, id string, more ...string) (string, error) {
		parts := append([]string{collection, id}, more...)
		for _, part := range parts {
			if part == "" || part == "." || part == ".." || strings.Contains(part, "/") {
				return "", errors.New("invalid segment")
			}
		}
		return strings.Join(parts, "/"), nil
	}}
}
