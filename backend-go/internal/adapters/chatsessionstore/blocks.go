package chatsessionstore

import (
	"context"
	"fmt"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

// Available checks a structured journal reference without returning the source document.
func (s *Store) Available(ctx context.Context, c apix.Call, kind, id string) bool {
	var ok bool
	owner := c.Tenant()
	err := s.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		if kind == "memory" {
			ok = s.memoryAvailable(tx, owner, id)
			return nil
		}
		collection := map[string]string{"task": "action_items", "goal": "goals", "capture": "conversations", "conversation": "conversations"}[kind]
		var row map[string]any
		found, err := tx.Get([]string{collection, id}, &row)
		ok = found && availableEntity(kind, row)
		return err
	})
	return err == nil && ok
}

func hidden(row map[string]any) bool {
	return row["pre_pairing_quarantined"] == true || row["home_hidden_reason"] == "pre_account_untrusted_capture" || row["hidden"] == true || row["suppressed"] == true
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
	if pyvalue.WithNumber(row["discarded"]) {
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
	ids := map[string]bool{}
	addEvidence(ids, row)
	ids[textOr(row["source_conversation_id"], "")] = true
	for _, source := range sourceIDs(row) {
		ids[source] = true
	}
	for _, source := range listItems(row["provenance"]) {
		if sourceField(source, "kind") == "conversation" {
			ids[sourceField(source, "id")] = true
		}
	}
	for source := range ids {
		if source == "" {
			continue
		}
		var marker map[string]any
		if gone, readErr := tx.Get([]string{"deleted_conversations", source}, &marker); readErr != nil || gone {
			return false
		}
	}
	return true
}

func legacyMemory(row map[string]any, owner, id string) bool {
	return row["id"] == id && (row["uid"] == nil || row["uid"] == owner) && !hidden(row) && !pyvalue.WithNumber(row["is_locked"]) && optionalText(row["content"]) != nil && !datetime(row["created_at"]).IsZero()
}
