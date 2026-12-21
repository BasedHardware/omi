package finalizationdocs

import (
	"context"
	"crypto/sha256"
	"fmt"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/finalization/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// CheckFoldedNotes rechecks the source and its current account authority in
// the same deletion-fenced transaction immediately before a paid v2 POST.
// The admission pin alone cannot authorize a later provider call.
func (s Store) CheckFoldedNotes(ctx context.Context, g queue.Guarded, in finalization.Intent, revision int64) error {
	if !in.FoldedSync() || in.Trigger != rules.SyncUpdate || in.RequiresBYOK || revision <= 0 {
		return finalization.ErrInvalid
	}
	return s.foldedAdmissionTxn(ctx, g, in.Ref, "notes_preflight", func(tx *docstore.Tx, _ docstore.Ref, row document, _ time.Time) error {
		job := field[map[string]any](row, foldedCustodyField)
		if !matchesFoldedJob(in, row, job) || row["finalization_job_id"] != in.JobID || row["finalization_revision"] != in.Revision ||
			(row["status"] != "processing" && row["status"] != "completed") || !eligibleNotesSource(row) {
			return finalization.ErrStale
		}
		if row["sync_content_revision"] != revision {
			return finalization.ErrSourceChanged
		}
		pin := field[map[string]any](job, pinAuthorityField)
		return liveNotesAuthority(tx, in.Ref.Owner, pin)
	})
}

func eligibleNotesSource(row document) bool {
	if field[string](row, "sync_merged_into") != "" || row["home_hidden_reason"] == "pre_account_untrusted_capture" || !notesProtection(row) {
		return false
	}
	for _, key := range []string{"discarded", "deleted", "is_deleted", "is_locked", "pre_pairing_quarantined", "recording", "v3_derived", "sync_bridge_pending", "deferred"} {
		if row[key] != nil && row[key] != false {
			return false
		}
	}
	hold, ok := row["sync_processing_hold"].(map[string]any)
	return row["sync_processing_hold"] == nil || ok && hold["held"] == false && hold["pending_since"] == nil
}

func notesProtection(row document) bool {
	level, present := row["data_protection_level"]
	return !present || level == "standard" || level == "enhanced"
}

func liveNotesAuthority(tx *docstore.Tx, uid string, pin document) error {
	generation, valid := pin["generation"].(int64)
	if !valid || generation < 0 || (pin["protection"] != "standard" && pin["protection"] != "enhanced") {
		return finalization.ErrStale
	}
	account, err := docstore.Doc("users", uid)
	if err != nil {
		return err
	}
	var user, privacy document
	found, err := tx.Get(account, &user)
	if err != nil {
		return err
	}
	if !found || !notesProtection(user) || user["migration_status"] != nil {
		return finalization.ErrStale
	}
	if user["byok"] != nil {
		config, ok := user["byok"].(map[string]any)
		if !ok || config["active"] != false {
			return finalization.ErrStale
		}
	}
	path, err := docstore.Doc("batch_pipeline_privacy", fmt.Sprintf("%x", sha256.Sum256([]byte(uid))))
	if err != nil {
		return err
	}
	if _, err = tx.Get(path, &privacy); err != nil {
		return err
	}
	current, present := privacy["generation"]
	if !present {
		current = int64(0)
	}
	if current != generation {
		return finalization.ErrStale
	}
	for _, key := range []string{"blocked", "purging", "go_deleting", "go_user_refused", "go_deletion_refused"} {
		if value, ok := privacy[key]; ok && value != false {
			return finalization.ErrStale
		}
	}
	return nil
}
