package chatsessionstore

import (
	"context"
	"errors"
	"fmt"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatsessions"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

// CheckBlocks checks generation and every referenced entity in the same fenced snapshot.
func (s *Store) CheckBlocks(ctx context.Context, c apix.Call, generation int64, refs []chatsessions.Subject, platform, version string) (string, error) {
	owner := c.Tenant()
	payload := s.historyForBlocks(ctx, c, refs)
	var code string
	err := s.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		// Eligibility fails closed in Python. Once eligible, failed entity
		// reads escape the handler instead of rejecting the journal entry.
		current, err := controlGeneration(tx)
		if err != nil {
			return err
		}
		if current != generation {
			code = "generation_mismatch"
			return nil
		}
		for _, ref := range refs {
			available, readErr := s.available(tx, ref, owner, payload, platform, version)
			if readErr != nil {
				return internalFailure()
			}
			if !available {
				code = "entity_unavailable"
				return nil
			}
		}
		code = ""
		return nil
	})
	if err != nil {
		if failure, ok := errors.AsType[*apix.Error](err); ok {
			return "", failure
		}
		return "capability_unavailable", nil
	}
	return code, nil
}

func (s *Store) historyForBlocks(ctx context.Context, c apix.Call, refs []chatsessions.Subject) string {
	if s.HistoryPayload == nil {
		return ""
	}
	for _, ref := range refs {
		if ref.Kind == "conversation" || ref.Kind == "capture" {
			return s.HistoryPayload(ctx, c)
		}
	}
	return ""
}

func (s *Store) available(tx docstore.TenantReadTx, ref chatsessions.Subject, owner, payload, platform, version string) (bool, error) {
	kind, id := ref.Kind, ref.ID
	if kind == "memory" {
		return s.memoryAvailable(tx, owner, id), nil
	}
	collection := map[string]string{"task": "action_items", "goal": "goals", "capture": "conversations", "conversation": "conversations"}[kind]
	if collection == "" {
		return false, nil
	}
	var row map[string]any
	found, err := tx.Get([]string{collection, id}, &row)
	if err != nil || !found || !availableEntity(kind, row) {
		return false, err
	}
	return collection != "conversations" || s.HistoryHidden == nil || !s.HistoryHidden(tx, row, payload, platform, version, s.now()), nil
}

func quarantined(row map[string]any) bool {
	return row["pre_pairing_quarantined"] == true || row["home_hidden_reason"] == "pre_account_untrusted_capture"
}

func hidden(row map[string]any) bool {
	return quarantined(row) || row["hidden"] == true || row["suppressed"] == true
}

func availableEntity(kind string, row map[string]any) bool {
	if kind == "goal" {
		return true
	}
	if pyvalue.WithNumber(row["deleted"]) || pyvalue.WithNumber(row["is_locked"]) || hidden(row) {
		return false
	}
	if kind == "task" {
		return true
	}
	if pyvalue.WithNumber(row["recording"]) || pyvalue.WithNumber(row["discarded"]) {
		return false
	}
	if kind == "capture" {
		return row["source"] == "omi"
	}
	return row["source"] == "desktop" && sourceField(row["external_data"], "conversation_role") == "meeting" && row["status"] == "completed"
}

func (s *Store) memoryAvailable(tx docstore.TenantReadTx, owner, id string) bool {
	var row map[string]any
	found, err := tx.Get([]string{"memory_items", id}, &row)
	if err != nil {
		return false
	}
	if found {
		if !activeMemory(row, owner, id) {
			return false
		}
	} else {
		if s.codec == nil {
			return false
		}
		receipt := fmt.Sprintf("receipt_%x", s.codec.Sign([]byte("memory-privacy-receipt.v2\n"+owner+"\n"+id)))
		for _, path := range [][]string{{"memory_deletion_receipts", receipt}, {"memory_historical_overrides", id}} {
			var prior map[string]any
			if present, readErr := tx.Get(path, &prior); readErr != nil || present {
				return false
			}
		}
		found, err = tx.Get([]string{"memories", id}, &row)
		if err != nil || !found || !legacyMemory(row, owner, id) {
			return false
		}
	}
	return sourcesVisible(tx, row)
}

func sourcesVisible(tx docstore.TenantReadTx, row map[string]any) bool {
	removed, err := deletedSources(tx, sourceIDs(row))
	return err == nil && len(removed) == 0
}

func legacyMemory(row map[string]any, owner, id string) bool {
	return row["id"] == id && (row["uid"] == nil || row["uid"] == owner) && !hidden(row) && !pyvalue.WithNumber(row["is_locked"]) && optionalText(row["content"]) != nil && !datetime(row["created_at"]).IsZero()
}
