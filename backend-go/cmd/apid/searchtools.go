package main

import (
	"os"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/searchtoolsstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/searchtools"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func (b *batch) searchtools() (apix.Unit, error) {
	var override, timeout string
	if b.docs != nil {
		override, timeout = os.Getenv("OMI_LIST_READ_BUDGET_SECONDS"), os.Getenv("HTTP_GET_TIMEOUT")
	}
	return searchtools.OverviewUnit(searchtoolsstore.Tiles{Budget: listReadBudget(override, timeout), Docs: b.docs, Clock: clock.System{}}), nil
}
