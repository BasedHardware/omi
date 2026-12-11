package main

import (
	"github.com/BasedHardware/omi/backend-go/internal/adapters/entitlementstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/entitlements"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func mountEntitlements(b *builder) (apix.Unit, error) {
	return entitlements.Unit(entitlements.Ports{Store: entitlementstore.NewUsage(b.Docs), Clock: b.Clock}), nil
}
