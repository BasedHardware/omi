package main

import (
	"os"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/homeproject"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/workstreamstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/workstreams"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func (b *batch) pendingWork() (apix.Unit, error) {
	if b.mode == 0 {
		return workstreams.PendingUnit(nil), nil
	}
	stage, err := syncStage()
	if err != nil {
		return apix.Unit{}, err
	}
	s := workstreamstore.New(b.docs, clock.System{}, newID).WithAttention(workstreamstore.AttentionConfig{ExpireNonRetryable: !strings.EqualFold(strings.TrimSpace(os.Getenv("PROCESSING_ATTENTION_NON_RETRYABLE_EXPIRY_ENABLED")), "false")})
	pending := workstreamstore.PendingWork{
		OwnershipEnabled: os.Getenv("HOME_PROCESSING_OWNERSHIP_ENABLED"),
		OwnershipUIDs:    os.Getenv("HOME_PROCESSING_OWNERSHIP_UIDS"),
		Stage:            stage, Store: s, Redis: b.redis}
	home := conversationListConfig(b.secret).Home
	if homeproject.StepEnabled(home) {
		pending.Step = func(row map[string]any, now time.Time) (string, error) {
			served, err := homeproject.ListRow(row, readmodel.ListRowInputs{Config: home, Now: now})
			step, ok := served["home_step"].(string)
			if !ok {
				return "", err
			}
			return step, err
		}
	}
	return workstreams.PendingUnit(pending), nil
}
