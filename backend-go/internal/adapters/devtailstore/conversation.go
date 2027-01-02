package devtailstore

import (
	"context"
	"maps"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/devtail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/transcriptparts"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

func (s *Store) conversation(ctx context.Context, c apix.Call, w devtail.Change) (doc, error) {
	ref, err := rowRef(c.Tenant(), "conversations", w.ID)
	if err != nil {
		return nil, err
	}
	tomb, err := rowRef(c.Tenant(), "deleted_conversations", w.ID)
	if err != nil {
		return nil, err
	}
	now := s.Clock.Now().UTC()
	var result doc
	initial := c.Operation("cleanup-" + w.ID)
	var cleanupID string
	owner := c.Tenant()
	err = s.Docs.Fenced(ctx, c, owner, func(tx *docstore.Tx) error {
		var row, marker doc
		found, e := tx.Get(ref, &row)
		if e != nil {
			return e
		}
		gone, e := tx.Get(tomb, &marker)
		if e != nil {
			return e
		}
		if gone && !found && w.Method == remove && text(marker["cleanup_pending"]) != "" {
			cleanupID = text(marker["cleanup_pending"])
			return nil
		}
		if !found || gone || unavailable(row, w.Method) {
			return devtail.Refuse(404, "Conversation not found")
		}
		if row["is_locked"] == true {
			return devtail.Refuse(402, "A paid plan is required to access this conversation.")
		}
		if w.Method == remove {
			cleanupID = initial
			return tombstoneConversation(tx, ref, tomb, row, w.ID, cleanupID, now)
		}
		result, e = patchConversation(tx, owner, ref, row, w, now)
		return e
	})
	if err != nil {
		return nil, err
	}
	if w.Method != remove {
		return result, nil
	}
	if err = s.cleanup(ctx, c, w.ID, cleanupID); err != nil {
		return nil, err
	}
	return s.finishDelete(ctx, c, tomb, cleanupID, true)
}

// unavailable reports a row no change may reach. The owner may still delete a withdrawn one.
func unavailable(row doc, method string) bool {
	return row["deleted"] == true || playback.Quarantined(row) || method != remove && playback.Withdrawn(row)
}

func tombstoneConversation(tx *docstore.Tx, ref, tomb docstore.Ref, row doc, id, op string, now time.Time) error {
	parts, err := transcriptparts.Children(tx, ref)
	if err != nil {
		return err
	}
	payload := docstore.ConversationTombstone(id, row, now)
	payload["cleanup_pending"] = op
	payload["client_session_id"] = nested(row, "external_data")["from_segments_client_session_id"]
	if err := tx.Create(tomb, payload); err != nil {
		return err
	}
	// Transcript parts, live or retired, go with the conversation in the same commit.
	if err := transcriptparts.Erase(tx, parts); err != nil {
		return err
	}
	return tx.Delete(ref)
}

func (s *Store) cleanup(ctx context.Context, c apix.Call, id, op string) error {
	for i, step := range []func(context.Context, apix.Call, string, string) error{s.Objects.DeleteEvidence, s.Index.DeleteConversation, s.Index.DeleteTranscriptChunks} {
		if err := c.Err(); err != nil {
			return err
		}
		if err := step(ctx, c, op+[]string{"-evidence", "-summary", "-chunks"}[i], id); err != nil {
			return err
		}
	}
	return nil
}

func patchConversation(tx *docstore.Tx, uid string, ref docstore.Ref, row doc, w devtail.Change, now time.Time) (doc, error) {
	if id := text(row["folder_id"]); id != "" {
		folder, err := rowRef(uid, "folders", id)
		if err != nil {
			return nil, err
		}
		var d doc
		if _, err = tx.Get(folder, &d); err != nil {
			return nil, err
		}
		row["folder_name"] = d["name"]
	}
	patch := doc{"updated_at": now}
	if title := w.Rows[0]["title"]; title != nil {
		structured := nested(row, "structured")
		if structured == nil {
			structured = doc{}
		}
		structured["title"] = title
		patch["structured"] = structured
		patch["user_title"], patch["summary_due_at"] = title, nil
	}
	if value, ok := w.Rows[0]["discarded"].(bool); ok {
		applyDiscard(row, patch, value)
	}
	maps.Copy(row, patch)
	out := project(row, "created_at started_at finished_at language source geolocation folder_id folder_name")
	out["structured"] = summary(row, true)
	out["id"], out["transcript_segments"] = w.ID, nil
	out["transcript_included"], out["participants_included"] = false, false
	out["participants"], out["person_ids"] = []any{}, []string{}
	return out, tx.Update(ref, patch)
}

func summary(row doc, detail bool) doc {
	d := nested(row, "structured")
	out := doc{"title": "", "overview": "", "category": "other", "emoji": "🧠"}
	if detail {
		out["action_items"], out["events"] = []any{}, []any{}
	}
	for k := range out {
		if d[k] != nil {
			out[k] = d[k]
		}
	}
	return out
}

func applyDiscard(row, patch doc, value bool) {
	patch["discarded"], patch["sync_relevance_user_kept"] = value, !value
	if value {
		return
	}
	if row["sync_relevance"] == "review" {
		patch["sync_relevance"] = "keep"
	}
	decision := nested(row, "relevance_decision")
	if row["discarded"] == true && decision["verdict"] == "discard" && decision["decided_by"] == "jev" {
		patch["jev_discard_restored"] = true
	}
}
