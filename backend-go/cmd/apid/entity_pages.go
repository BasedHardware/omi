package main

import (
	"context"
	"os"

	"github.com/BasedHardware/omi/backend-go/cmd/apid/reviewwire"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/historygate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncreceipts"
	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func (b *batch) entityPages() (apix.Unit, error) {
	enabled, _ := reviewSettings()
	reader := reviewwire.Reader(b.docs, clock.System{}, b.secret, listMaxDocuments(os.Getenv("OMI_LIST_READ_MAX_DOCUMENTS")), listReadBudget(os.Getenv("OMI_LIST_READ_BUDGET_SECONDS"), os.Getenv("HTTP_GET_TIMEOUT")))
	if b.flags != nil {
		gate := syncreceipts.Gate{Snapshot: b.flags.Snapshot}
		reader.PageHistory = reviewwire.History(clock.System{}, os.Getenv("MARKETPLACE_APP_REVIEWERS"))
		reader.HistoryPayload = func(ctx context.Context, c apix.Call) (string, bool) {
			return gate.FreshPayload(ctx, c, historygate.Key, historygate.MaxFlagAge)
		}
	}
	// The production overlay forbids the retired override, including an empty binding.
	const retiredOverride = "DREAM_AGENT_PAID_PERCENT"
	_, reader.UnsupportedAudience = os.LookupEnv(retiredOverride)
	return review.Pages(reader.WithAudience(os.Getenv, 100), enabled), nil
}
