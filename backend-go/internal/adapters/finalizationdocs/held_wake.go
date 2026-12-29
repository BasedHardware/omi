package finalizationdocs

import (
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const ownershipProbeSeconds = 3600

type heldWake struct {
	ref     docstore.Ref
	dueAt   float64
	version time.Time
}

func heldWakeRef(ref finalization.Ref) (docstore.Ref, error) {
	key := sha256.Sum256([]byte(ref.Owner + "\x00" + ref.ID))
	return docstore.Doc("sync_reprocess_outbox", hex.EncodeToString(key[:]))
}

func readHeldWake(tx *docstore.Tx, ref finalization.Ref, token string) (heldWake, error) {
	if token == "" {
		return heldWake{}, nil
	}
	path, err := heldWakeRef(ref)
	if err != nil {
		return heldWake{}, err
	}
	var row document
	found, err := tx.Get(path, &row)
	if err != nil || !found {
		return heldWake{}, err
	}
	if row["task_token"] != token || row["uid"] != ref.Owner || row["conversation_id"] != ref.ID ||
		!field[bool](row, "sync_hold") || field[bool](row, "dormant") || (row["owner"] != nil && row["owner"] != "") ||
		field[bool](row, "effects_only") || field[bool](row, "summary_repair") ||
		row["first_week_forced_policy"] != nil || row["record_notes_producers"] != nil {
		return heldWake{}, nil
	}
	due := field[float64](row, "due_at")
	if due == 0 {
		due = float64(field[int64](row, "due_at"))
	}
	if due <= 0 {
		return heldWake{}, nil
	}
	return heldWake{ref: path, dueAt: due + ownershipProbeSeconds}, nil
}

// Retire the producer wake only when the same transaction commits the Go
// owner. If the bind never commits, the existing wake can POST the pin again.
func (wake heldWake) park(tx *docstore.Tx) error {
	if wake.dueAt == 0 {
		return nil
	}
	var token [16]byte
	if _, err := rand.Read(token[:]); err != nil {
		return err
	}
	return tx.UpdateAtVersion(wake.ref, document{
		"dormant": true, "finalization_owner_parked": true, "deferred_reason": "finalization_owned_elsewhere",
		"due_at": wake.dueAt, "task_due_at": nil, "task_token": hex.EncodeToString(token[:]),
		"owner": nil, "lease_until": 0, "summary_seen_by": nil,
	}, wake.version)
}
