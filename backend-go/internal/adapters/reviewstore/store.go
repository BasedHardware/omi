// Package reviewstore reads the Python Review records under the account deletion fence.
package reviewstore

import (
	"context"
	"math"
	"path"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Store reads Review projections from Firestore.
type Store struct {
	docs                *docstore.Store
	clock               clock.Clock
	codec               crypt.Codec
	completedDay        func(string) bool
	PageHistory         PageHistory
	UnsupportedAudience bool
	DecodeMemory        func(crypt.Codec, string, map[string]any) bool
	CardVisible         func(map[string]any, bool) (bool, error)
	HistoryPayload      func(context.Context, apix.Call) (string, bool)
	prepare             PrepareConversation
	pageLimit           int
	audience            DreamAudience
	hideUndecided       bool
	stage               string
	legacy              []string
	readTime            time.Duration
}

// New binds the staged store to the deployment codec and producer's recap cohort.
func New(docs *docstore.Store, clk clock.Clock, secret string, completedDay func(string) bool) *Store {
	return &Store{docs: docs, clock: clk, codec: crypt.New(secret), completedDay: completedDay}
}

// Projects lists the first 500 workstreams by document ID before filtering, as
// backend/utils/entity_pages.py:88-97 does.
func (s *Store) Projects(ctx context.Context, call apix.Call) ([]review.Entity, error) {
	result := []review.Entity{}
	readErr := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		var state map[string]any
		if _, err := tx.Get([]string{"task_intelligence_control", "state"}, &state); err != nil {
			return err
		}
		generation := accountGeneration(state)
		rows, err := tx.ScanChildren(nil, docstore.GroupScan{
			Collection: "workstreams", Fields: []string{"status", "account_generation", "title"}, Limit: 500,
		})
		if err != nil {
			return err
		}
		for _, row := range rows {
			if !matchesGeneration(row.Fields, generation) {
				continue
			}
			switch row.Fields["status"] {
			case "deleted", "cancelled":
				continue
			}
			title, ok := row.Fields["title"].(string)
			if !ok {
				return review.MalformedProjection()
			}
			result = append(result, review.Entity{ID: path.Base(row.Path), Type: "project", Name: title})
		}
		return nil
	})
	return result, readErr
}

func matchesGeneration(fields map[string]any, generation int64) bool {
	raw, present := fields["account_generation"]
	if !present {
		return generation == 0
	}
	value, numeric := numericGeneration(raw)
	return numeric && value == generation
}

// Python falls back to the default control if persisted fields fail validation.
func accountGeneration(state map[string]any) int64 {
	for key := range state {
		switch key {
		case "account_generation", "workflow_mode", "chat_first_ui_enabled":
		default:
			return 0
		}
	}
	if mode, present := state["workflow_mode"]; present {
		switch mode {
		case "off", "shadow", "write", "read":
		default:
			return 0
		}
	}
	raw := state["account_generation"]
	if text, ok := raw.(string); ok {
		value, err := strconv.ParseInt(strings.TrimSpace(text), 10, 64)
		if err == nil {
			return max(0, value)
		}
		return 0
	}
	generation, valid := numericGeneration(raw)
	if !valid {
		return 0
	}
	return generation
}

// Python compares integral doubles and booleans to the integer workflow generation.
func numericGeneration(raw any) (int64, bool) {
	switch value := raw.(type) {
	case int64:
		return value, value >= 0
	case float64:
		if value >= 0 && value < float64(math.MaxInt64) && math.Trunc(value) == value {
			return int64(value), true
		}
	case bool:
		if value {
			return 1, true
		}
		return 0, true
	}
	return 0, false
}
