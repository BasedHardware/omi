// Package reviewstore reads the Python Review records under the account deletion fence.
package reviewstore

import (
	"context"
	"errors"
	"path"

	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Store reads Review projections from Firestore.
type Store struct {
	docs         *docstore.Store
	clock        clock.Clock
	codec        crypt.Codec
	completedDay func(string) bool
}

// New binds the staged store to the deployment codec and producer's recap cohort.
func New(docs *docstore.Store, clk clock.Clock, secret string, completedDay func(string) bool) *Store {
	return &Store{docs: docs, clock: clk, codec: crypt.New(secret), completedDay: completedDay}
}

// Projects lists the first 500 workstreams by document ID before filtering, as
// backend/utils/entity_pages.py:88-97 does.
func (s *Store) Projects(ctx context.Context, call apix.Call) ([]review.Entity, error) {
	uid := call.Tenant()
	root, err := docstore.Doc("users", uid)
	if err != nil {
		return nil, err
	}
	control, err := docstore.Doc("users", uid, "task_intelligence_control", "state")
	if err != nil {
		return nil, err
	}
	result := []review.Entity{}
	readErr := s.docs.FencedRead(ctx, call, uid, func(tx *docstore.Tx) error {
		var state map[string]any
		if _, err := tx.Get(control, &state); err != nil {
			return err
		}
		generation := accountGeneration(state)
		rows, err := tx.ScanChildren(root, docstore.GroupScan{
			Collection: "workstreams", Fields: []string{"status", "account_generation", "title"}, Limit: 500,
		})
		if err != nil {
			return err
		}
		for _, row := range rows {
			status := row.Fields["status"]
			raw, present := row.Fields["account_generation"]
			value, integer := raw.(int64)
			if status == "deleted" || status == "cancelled" || (present && !integer) || value != generation {
				continue
			}
			title, ok := row.Fields["title"].(string)
			if !ok {
				return errors.New("invalid stored project title")
			}
			result = append(result, review.Entity{ID: path.Base(row.Path), Type: "project", Name: title})
		}
		return nil
	})
	return result, readErr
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
	if generation, ok := state["account_generation"].(int64); ok {
		return max(0, generation)
	}
	return 0
}
