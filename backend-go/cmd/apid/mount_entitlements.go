package main

import (
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/entitlementstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/entitlements"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func mountEntitlements(b *builder) (apix.Unit, error) {
	if b.Docs == nil || b.Clock == nil {
		return apix.Unit{}, errors.New("entitlements mount requires Firestore and a clock")
	}
	return entitlements.Unit(entitlements.Ports{Store: entitlementstore.NewUsage(b.Docs), Clock: b.Clock}), nil
}
