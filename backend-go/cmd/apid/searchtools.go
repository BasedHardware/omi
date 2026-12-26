package main

import (
	"os"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/searchtoolsstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/searchtools"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func (b *batch) searchtools() (apix.Unit, error) {
	views := conversationviews.New(b.docs, crypt.New(b.secret))
	var override, timeout string
	if b.docs != nil {
		override, timeout = os.Getenv("OMI_LIST_READ_BUDGET_SECONDS"), os.Getenv("HTTP_GET_TIMEOUT")
	}
	return searchtools.Unit(searchtoolsstore.Store{Budget: listReadBudget(override, timeout), Docs: b.docs, Clock: clock.System{}, Count: views.Count}), nil
}
