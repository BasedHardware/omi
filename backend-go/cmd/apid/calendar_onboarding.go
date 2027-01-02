package main

import (
	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationstailstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/integrationstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func (b *batch) calendarOnboarding() (apix.Unit, error) {
	return integrationstail.CalendarOnboarding(integrationstailstore.Store{Docs: b.docs}, clock.System{}), nil
}
