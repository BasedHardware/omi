package usercontentstore

import (
	"context"
	"encoding/json"
	"errors"
	"regexp"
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
		Fields: strings.Fields("id app_id plugin_id metadata client_message_id clientTurnId chat_session_id created_at langsmith_run_id prompt_name prompt_commit"), Limit: 1,
	})
	if err != nil {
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
	var message record
	if len(rows) > 0 {
		message = rows[0].Fields
		ref, refErr := child(owner, "messages", documentID(rows[0].Path))
		if refErr != nil {
			return refErr
		}
		var value any
		if r.Value != 0 {
			value = r.Value
		}
		if err := tx.Update(ref, record{"rating": value}); err != nil {
			return err
		}
	}
	metrics, ledger := ratingRows(base, r, message, key, eventID)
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
	if app := firstString(message, "app_id", "plugin_id"); app != "" {
		metrics["app_id"] = app
	}
	if kind := notificationKind(message); kind != "" {
		metrics["notification_kind"] = kind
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

func firstString(row record, keys ...string) string {
	for _, key := range keys {
		if v, ok := row[key].(string); ok && v != "" {
			return v
		}
	}
	return ""
}

func notificationKind(message record) string {
	var metadata record
	var key string
	switch raw := message["metadata"].(type) {
	case record:
		metadata = raw
	case string:
		if strings.HasPrefix(raw, "notification:") {
			key = raw
		} else if json.Unmarshal([]byte(raw), &metadata) != nil {
			metadata = nil
		}
	}
	if key == "" {
		key = firstString(metadata, "continuityKey", "continuity_key")
	}
	if key == "" {
		key = firstString(message, "client_message_id", "clientTurnId")
	}
	match := regexp.MustCompile(`^notification:(?:([A-Za-z0-9_]+):)?[0-9a-fA-F-]{8,}$`).FindStringSubmatch(key)
	if match == nil {
		return ""
	}
	if match[1] == "" {
		return "general"
	}
	return match[1]
}

func ratingBuild(values ...string) string {
	var fallback string
	for _, value := range values {
		value = strings.TrimSpace(value)
		suffix := value[strings.LastIndex(value, "+")+1:]
		if n, err := strconv.ParseUint(strings.TrimSpace(suffix), 10, 64); err == nil {
			return strconv.FormatUint(n, 10)
		}
		if fallback == "" && regexp.MustCompile(`^[0-9]{1,3}[.][0-9]{1,3}[.][0-9]{1,5}$`).MatchString(value) {
			fallback = value
		}
	}
	return fallback
}
