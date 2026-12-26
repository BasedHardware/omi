package convwritestore

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func digest(text string) string {
	sum := sha256.Sum256([]byte(text))
	return hex.EncodeToString(sum[:])
}

func stamp(v time.Time) string {
	if v.Nanosecond()/1000 != 0 {
		return v.UTC().Format("2006-01-02T15:04:05.000000")
	}
	return v.UTC().Format("2006-01-02T15:04:05")
}

// Mutate commits the edit and its immutable acknowledgement together.
// The receipt's own update time is the post-edit revision even on a later replay.
func (s *Store) Mutate(ctx context.Context, c apix.Call, m convwrite.Mutation) (map[string]any, error) {
	uid := c.Tenant()
	ref, err := docstore.Doc("users", uid, "conversations", m.ID)
	if err != nil {
		return nil, err
	}
	receipt, err := docstore.Doc("users", uid, "conversations", m.ID, "mutation_receipts", digest(m.ClientID))
	if err != nil {
		return nil, err
	}
	intent, ok := rules.CanonicalJSON(map[string]any{"base_revision": stamp(m.Base) + "+00:00", "operation": m.Operation}, true)
	if !ok {
		return nil, convwrite.ErrReceipt
	}
	fp := digest(intent)
	err = s.Docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		return s.stageMutation(tx, uid, ref, receipt, m, fp)
	})
	if errors.Is(err, errReused) {
		return reused(m), nil
	}
	if err != nil {
		return nil, err
	}
	return s.readReceipt(ctx, c, m, receipt, fp)
}
func (s *Store) readReceipt(ctx context.Context, c apix.Call, m convwrite.Mutation, receipt docstore.Ref, fp string) (map[string]any, error) {
	var ack map[string]any
	var committed time.Time
	err := s.Docs.FencedRead(ctx, c, c.Tenant(), func(tx *docstore.Tx) error {
		var readErr error
		committed, readErr = tx.GetVersion(receipt, &ack)
		return readErr
	})
	if err != nil {
		return nil, err
	}
	if committed.IsZero() {
		return nil, convwrite.ErrReceipt
	}
	if !matchReceipt(m, ack, fp) {
		return reused(m), nil
	}
	return ackResponse(ack, committed)
}

var errReused = errors.New("mutation id reused")

func matchReceipt(m convwrite.Mutation, ack map[string]any, fp string) bool {
	return ack["client_mutation_id"] == m.ClientID && ack["fingerprint"] == fp
}

func reused(m convwrite.Mutation) map[string]any {
	return map[string]any{"status": "conflict", "code": "mutation_id_reused", "client_mutation_id": m.ClientID, "conversation_id": m.ID, "conversation": nil}
}

func ackResponse(ack map[string]any, committed time.Time) (map[string]any, error) {
	response, ok := ack["response"].(map[string]any)
	if !ok {
		return nil, convwrite.ErrReceipt
	}
	if state, ok := response["conversation"].(map[string]any); ok {
		if ack["revision_source"] == "receipt_update_time" && response["status"] != "conflict" {
			state["revision"] = stamp(committed) + "Z"
		} else if rev, ok := state["revision"].(time.Time); ok {
			state["revision"] = stamp(rev) + "Z"
		}
	}
	out := map[string]any{"status": response["status"], "client_mutation_id": response["client_mutation_id"], "conversation_id": response["conversation_id"], "conversation": nil}
	if response["status"] == "conflict" {
		out["code"] = response["code"]
	}
	if state, ok := response["conversation"].(map[string]any); ok {
		if state["revision"] == nil {
			return nil, errors.New("missing revision")
		}
		visibility := "private"
		if value, ok := state["visibility"].(string); ok {
			visibility = value
		}
		out["conversation"] = map[string]any{"revision": state["revision"], "title": state["title"], "starred": truthy(state["starred"]), "folder_id": state["folder_id"], "visibility": visibility}
	} else if response["status"] != "conflict" {
		return nil, errors.New("missing acknowledgement state")
	}
	return out, nil
}

func mutationReceipt(m convwrite.Mutation, fp string, version time.Time, row map[string]any) (map[string]any, map[string]any) {
	current := version.UTC().Truncate(time.Microsecond)
	var generated any
	if structured, ok := row["structured"].(map[string]any); ok {
		if title, ok := structured["title"].(string); ok {
			generated = title
		}
	}
	title := generated
	if user, ok := row["user_title"].(string); ok {
		title = user
	}
	visibility := row["visibility"]
	if !truthy(visibility) {
		visibility = "private"
	}
	state := map[string]any{"revision": current, "title": title, "starred": truthy(row["starred"]), "folder_id": row["folder_id"], "visibility": visibility}
	response := map[string]any{"status": "ok", "conversation_id": m.ID, "client_mutation_id": m.ClientID, "conversation": state}
	ack := map[string]any{"schema_version": 1, "client_mutation_id": m.ClientID, "fingerprint": fp, "response": response}
	if !m.Base.Equal(current) {
		response["status"] = "conflict"
		response["code"] = "base_revision_mismatch"
		return nil, ack
	}
	var patch map[string]any
	if value, ok := m.Operation["title"].(string); ok {
		state["title"] = value
		if row["user_title"] != value || generated != value {
			patch = map[string]any{"structured.title": value, "user_title": value, "summary_due_at": nil}
		}
	} else if value := m.Operation["starred"]; value != state["starred"] {
		state["starred"] = value
		patch = map[string]any{"starred": value}
	}
	ack["revision_source"] = "stored"
	if patch != nil {
		delete(state, "revision")
		ack["revision_source"] = "receipt_update_time"
	}
	return patch, ack
}

func (s *Store) stageMutation(tx *docstore.Tx, uid string, ref, receipt docstore.Ref, m convwrite.Mutation, fp string) error {
	var prior, row map[string]any
	exists, readErr := tx.Get(receipt, &prior)
	if readErr != nil {
		return readErr
	}
	version, readErr := tx.GetVersion(ref, &row)
	if readErr != nil {
		return readErr
	}
	if exists {
		if !matchReceipt(m, prior, fp) {
			return errReused
		}
		return nil
	}
	if version.IsZero() {
		return convwrite.ErrMissing
	}
	if truthy(row["is_locked"]) {
		return convwrite.ErrLocked
	}
	fields, ack := mutationReceipt(m, fp, version, row)
	if len(fields) > 0 {
		if stageErr := s.StageEdit(tx, uid, m.ID, fields, version); stageErr != nil {
			return stageErr
		}
	}
	return tx.Create(receipt, ack)
}
