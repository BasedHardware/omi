package main

import (
	"context"
	"os"
	"strings"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/reviewwire"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/historygate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncreceipts"
	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func (b *batch) entityPages() (apix.Unit, error) {
	enabled := strings.EqualFold(strings.TrimSpace(os.Getenv("REVIEW_SURFACE_MODE")), "on")
	reader := reviewwire.Reader(b.docs, clock.System{}, b.secret, listMaxDocuments(os.Getenv("OMI_LIST_READ_MAX_DOCUMENTS")), listReadBudget(os.Getenv("OMI_LIST_READ_BUDGET_SECONDS"), os.Getenv("HTTP_GET_TIMEOUT")))
	if b.flags != nil {
		gate := syncreceipts.Gate{Snapshot: b.flags.Snapshot}
		reader.PageHistory = reviewwire.History(clock.System{}, os.Getenv("MARKETPLACE_APP_REVIEWERS"))
		reader.HistoryPayload = func(ctx context.Context, c apix.Call) (string, bool) {
			return gate.FreshPayload(ctx, c, historygate.Key, historygate.MaxFlagAge)
		}
	}
	return review.Pages(reader.WithAudience(os.Getenv), enabled), nil
}
