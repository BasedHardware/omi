// The users mount supplies Firestore, Redis, and the shared request clock.
package main

import (
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/userstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/users"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func mountUsers(b *builder) (apix.Unit, error) {
	version, _ := b.Env("FIRESTORE_CACHE_GLOBAL_VERSION")
	if b.Clock == nil {
		return apix.Unit{}, errors.New("users mount requires a clock")
	}
	return users.Unit(users.Ports{Store: userstore.New(b.Docs, b.Redis, version, b.Log), Clock: b.Clock}), nil
}

// Check the mount signature here while the captain owns the generated inventory.
var _ func(*builder) (apix.Unit, error) = mountUsers
