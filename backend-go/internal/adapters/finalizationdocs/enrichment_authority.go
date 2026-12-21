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

// FoldedPrivacyGeneration reads only the pin already observed by BeginSync.
// It cannot grant authority without the independent live preflight.
func FoldedPrivacyGeneration(row map[string]any) *int64 {
	job := field[map[string]any](row, foldedCustodyField)
	pin := field[map[string]any](job, pinAuthorityField)
	generation, valid := pin["generation"].(int64)
	if !valid || generation < 0 || (pin["protection"] != "standard" && pin["protection"] != "enhanced") {
		return nil
	}
	return &generation
}

// CheckFoldedNotes follows Python's live privacy walk order. Missing or
// restricted accounts must not cause a transcript read.
func (s Store) CheckFoldedNotes(ctx context.Context, g queue.Guarded, claim finalization.Claim, revision int64, generation *int64) error {
	in := claim.Intent
	if !s.SyncOnly || !in.FoldedSync() || in.Trigger != rules.SyncUpdate || in.RequiresBYOK || revision <= 0 || claim.Epoch <= 0 {
		return finalization.ErrInvalid
	}
	if generation == nil {
		return finalization.ErrStale
	}
	path, err := conversationRef(in.Ref)
	if err != nil {
		return err
	}
	attempts, err := s.Docs.FencedLimited(ctx, g, in.Ref.Owner, foldedTxnAttempts, func(tx *docstore.Tx) error {
		if checkErr := liveNotesAuthority(tx, in.Ref.Owner, *generation, s.Clock.Now()); checkErr != nil {
			return checkErr
		}
		deleted, readErr := conversationTombstoned(tx, in.Ref)
		if readErr != nil {
			return readErr
		}
		if deleted {
			return finalization.ErrStale
		}
		var row document
		if _, readErr = tx.Get(path, &row); readErr != nil {
			return readErr
		}
		return checkNotesBinding(claim, row, revision, *generation)
	})
	if s.ObserveFoldedAttempts != nil {
		s.ObserveFoldedAttempts("notes_preflight", attempts)
	}
	return classify(err)
}

func checkNotesBinding(claim finalization.Claim, row document, revision, generation int64) error {
	in := claim.Intent
	job := field[map[string]any](row, foldedCustodyField)
	pin := FoldedPrivacyGeneration(row)
	if pin == nil || *pin != generation || !matchesFoldedJob(in, row, job) || !owns(job, claim) || row["finalization_job_id"] != in.JobID || row["finalization_revision"] != in.Revision ||
		(row["status"] != "processing" && row["status"] != "completed") || !eligibleNotesSource(row) {
		return finalization.ErrStale
	}
	if row["sync_content_revision"] != revision {
		return finalization.ErrSourceChanged
	}
	return nil
}

func eligibleNotesSource(row document) bool {
	// A formerly ordinary source can move under a batch owner after admission.
	if row["record_lane_owner"] == "batch_live_v1" || row["record_lane_owner"] == "batch_sync_v1" || field[string](row, "capture_group") != "" {
		return false
	}
	return readableNotesSource(row)
}

func readableNotesSource(row document) bool {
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

// Match database.users.is_byok_active, including the inclusive seven-day heartbeat.
func activeBYOK(raw any, now time.Time) bool {
	if raw == nil {
		return false
	}
	config, ok := raw.(map[string]any)
	if !ok {
		return true
	}
	seen, ok := config["last_seen_at"].(time.Time)
	return config["active"] == true && ok && now.Sub(seen) <= 7*24*time.Hour
}

func liveNotesAuthority(tx *docstore.Tx, uid string, generation int64, now time.Time) error {
	current, _, err := notesAccount(tx, uid, now)
	if err != nil {
		return err
	}
	if current != generation {
		return finalization.ErrStale
	}
	return nil
}

// Ordinary sync still fences these profiles. An unpaid session can return
// its existing task to Python without accessing the protected source.
var errPythonProfile = fmt.Errorf("unsupported notes profile: %w", finalization.ErrStale)

func notesAccount(tx *docstore.Tx, uid string, now time.Time) (int64, document, error) {
	account, err := docstore.Doc("users", uid)
	if err != nil {
		return 0, nil, err
	}
	var user, privacy document
	found, err := tx.Get(account, &user)
	if err != nil {
		return 0, nil, err
	}
	if !found {
		return 0, nil, finalization.ErrStale
	}
	if !notesProtection(user) || user["migration_status"] != nil || activeBYOK(user["byok"], now) {
		return 0, nil, errPythonProfile
	}
	path, err := docstore.Doc("batch_pipeline_privacy", fmt.Sprintf("%x", sha256.Sum256([]byte(uid))))
	if err != nil {
		return 0, nil, err
	}
	if _, err = tx.Get(path, &privacy); err != nil {
		return 0, nil, err
	}
	current, present := privacy["generation"].(int64)
	if _, exists := privacy["generation"]; exists && !present || current < 0 {
		return 0, nil, finalization.ErrStale
	}
	for _, key := range []string{"blocked", "purging", "go_deleting", "go_user_refused", "go_deletion_refused"} {
		if value, ok := privacy[key]; ok && value != false {
			return 0, nil, finalization.ErrStale
		}
	}
	return current, user, nil
}
