package usercontentstore

import (
	"context"
	"errors"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/usercontent"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// ChatRating commits a message rating and its reporting records under the same deletion fence.
func (s *Store) ChatRating(ctx context.Context, c apix.Call, r usercontent.Rating) error {
	owner := c.Tenant()
	parent, err := docstore.Doc("users", owner)
	if err != nil {
		return err
	}
	key := legacyID("chat_message" + r.ID)
	analytics, err := docstore.Doc("analytics", key)
	if err != nil {
		return err
	}
	eventID := s.newID()
	event, err := docstore.Doc("feedback_events", eventID)
	if err != nil {
		return err
	}
	now := s.clock.Now().UTC()
	return s.docs.Fenced(ctx, c, owner, func(tx *docstore.Tx) error {
		return writeChatRating(tx, parent, analytics, event, record{"uid": owner, "value": r.Value, "created_at": now}, r, key, eventID)
	})
}

func writeChatRating(tx *docstore.Tx, parent, analytics, event docstore.Ref, base record, r usercontent.Rating, key, eventID string) error {
	rows, err := tx.ScanChildren(parent, docstore.GroupScan{
		Collection: "messages", Filters: []docstore.Filter{{Field: "id", Operator: "==", Value: r.ID}},
		Fields: strings.Fields("id app_id chat_session_id created_at langsmith_run_id prompt_name prompt_commit"), Limit: 1,
	})
	if err != nil || len(rows) == 0 {
		return err
	}
	owner, ok := base["uid"].(string)
	if !ok {
		return usercontent.ErrUnavailable
	}
	prior, err := get(tx, analytics)
	if err != nil && !errors.Is(err, usercontent.ErrMissing) {
		return err
	}
	ref, err := child(owner, "messages", documentID(rows[0].Path))
	if err != nil {
		return err
	}
	var value any
	if r.Value != 0 {
		value = r.Value
	}
	if err := tx.Update(ref, record{"rating": value}); err != nil {
		return err
	}
	metrics, ledger := ratingRows(base, r, rows[0].Fields, key, eventID)
	if prior == nil || prior["uid"] == owner {
		if err := tx.Set(analytics, metrics); err != nil {
			return err
		}
	}
	if r.Value < -1 || r.Value > 1 {
		return nil
	}
	return tx.Create(event, ledger)
}

func ratingRows(base record, r usercontent.Rating, message record, key, eventID string) (record, record) {
	reason, _, _ := strings.Cut(r.Reason, ":")
	switch strings.TrimSpace(reason) {
	case "not_about_me", "already_done", "wrong_facts", "bad_timing", "not_useful", "other", "too_verbose", "incorrect_or_hallucination", "not_helpful_or_irrelevant", "didnt_follow_instructions":
		base["reason"] = strings.TrimSpace(reason)
	}
	base["platform"] = "mobile"
	version := []rune(strings.TrimSpace(r.Version))
	if len(version) > 0 {
		base["app_version"] = string(version[:min(len(version), 64)])
	}
	if build := ratingBuild(r.Build, r.Version); build != "" {
		base["app_build"] = build
	}
	if app, ok := message["app_id"].(string); ok && app != "" {
		base["app_id"] = app
	}
	metrics := record{"id": key, "type": "chat_message", "message_id": r.ID}
	ledger := record{"id": eventID, "surface": "chat_text", "target_kind": "chat_message", "target_id": r.ID}
	for field, value := range base {
		metrics[field], ledger[field] = value, value
	}
	for _, field := range []string{"chat_session_id", "langsmith_run_id", "prompt_name", "prompt_commit"} {
		if value, ok := message[field].(string); ok && value != "" {
			ledger[field] = value
		}
	}
	if value := message["created_at"]; value != nil {
		ledger["target_created_at"] = value
	}
	return metrics, ledger
}

func ratingBuild(values ...string) string {
	for _, value := range values {
		value = strings.TrimSpace(value)
		_, suffix, hasSuffix := strings.Cut(value, "+")
		if hasSuffix {
			value = suffix
		}
		if n, err := strconv.ParseUint(value, 10, 32); err == nil {
			return strconv.FormatUint(n, 10)
		}
	}
	return ""
}
