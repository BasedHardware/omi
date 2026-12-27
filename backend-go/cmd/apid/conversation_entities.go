package main

import (
	"context"
	"os"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/reviewwire"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/historygate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncreceipts"
	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func (b *batch) conversationEntities() (apix.Unit, error) {
	enabled := strings.EqualFold(strings.TrimSpace(os.Getenv("REVIEW_SURFACE_MODE")), "on")
	limit := listMaxDocuments(os.Getenv("OMI_LIST_READ_MAX_DOCUMENTS"))
	budget := listReadBudget("", os.Getenv("HTTP_GET_TIMEOUT"))
	// The projection uses the uncapped list budget override.
	if seconds, err := strconv.ParseFloat(strings.TrimSpace(os.Getenv("OMI_LIST_READ_BUDGET_SECONDS")), 64); err == nil {
		budget = time.Duration(max(0, seconds) * float64(time.Second))
	}
	reader := reviewwire.Reader(b.docs, clock.System{}, b.secret, limit, budget)
	if b.flags != nil {
		gate := syncreceipts.Gate{Snapshot: b.flags.Snapshot}
		reader.PageHistory = reviewwire.History(clock.System{}, os.Getenv("MARKETPLACE_APP_REVIEWERS"))
		reader.HistoryPayload = func(ctx context.Context, c apix.Call) (string, bool) {
			return gate.FreshPayload(ctx, c, historygate.Key, historygate.MaxFlagAge)
		}
	}
	return review.ConversationEntities(reader, enabled), nil
}
