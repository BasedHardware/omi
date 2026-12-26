package chatsessionstore

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"net/http"
	"regexp"
	"strings"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatsessions"
	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/httpx"
)

// Rate preserves the separate message, analytics and best-effort ledger commits.
func (s *Store) Rate(ctx context.Context, c apix.Call, r chatsessions.Rating) (chatsessions.Status, error) {
	owner := c.Tenant()
	if !r.Desktop {
		r.Build = rules.AppBuild(r.Build, r.Version)
		if r.Build == "unknown" {
			r.Build = ""
		}
		version := []rune(strings.TrimSpace(r.Version))
		r.Version = string(version[:min(len(version), 64)])
	}
	parent, err := docstore.Doc("users", owner)
	if err != nil {
		return chatsessions.Status{}, storageError(err)
	}
	var value int64
	var vote any
	if r.Value != nil {
		value = *r.Value
		vote = value
	}
	var fields map[string]any
	err = s.docs.Fenced(ctx, c, owner, func(tx *docstore.Tx) error {
		fields = nil
		scan := messageByID(r.ID)
		scan.Fields = append(scan.Fields, "clientTurnId")
		rows, scanErr := tx.ScanChildren(parent, scan)
		if scanErr != nil || len(rows) == 0 {
			return scanErr
		}
		fields = rows[0].Fields
		ref, refErr := docstore.Doc("users", owner, messages, rowID(rows[0]))
		if refErr != nil {
			return refErr
		}
		return tx.Update(ref, map[string]any{"rating": vote})
	})
	if err != nil {
		return chatsessions.Status{}, storageError(err)
	}
	if fields == nil && r.Desktop {
		return chatsessions.Status{}, &apix.Error{Status: 404, Reason: apix.ReasonInvalidRequest, Detail: "Message not found"}
	}
	err = s.writeAnalytics(ctx, c, r, value, fields)
	if err != nil {
		return chatsessions.Status{}, storageError(err)
	}
	if value >= -1 && value <= 1 {
		err = s.feedback(ctx, c, r, value)
		if errors.Is(err, docstore.ErrOwnerDeleting) {
			return chatsessions.Status{}, err
		}
	}
	if !r.Desktop && s.smith != nil {
		s.submitFeedback(ctx, c, r.ID, value)
	}
	return chatsessions.Status{Status: "ok"}, nil
}

func (s *Store) writeAnalytics(ctx context.Context, c apix.Call, r chatsessions.Rating, value int64, fields map[string]any) error {
	owner := c.Tenant()
	hash := sha256.Sum256([]byte("chat_message" + r.ID))
	hash[6] = hash[6]&15 | 64
	hash[8] = hash[8]&63 | 128
	key := uuid.UUID(hash[:16]).String()
	analytics, err := docstore.Doc("analytics", key)
	if err != nil {
		return err
	}
	metrics := s.ratingFields(owner, key, r, value)
	metrics["type"] = "chat_message"
	metrics["message_id"] = r.ID
	if app := textOr(fields["app_id"], textOr(fields["plugin_id"], "")); app != "" {
		metrics["app_id"] = app
	}
	if kind := notificationKind(fields); kind != "" {
		metrics["notification_kind"] = kind
	}
	return s.docs.Fenced(ctx, c, owner, func(tx *docstore.Tx) error {
		var previous map[string]any
		exists, readErr := tx.Get(analytics, &previous)
		if readErr != nil || (exists && previous["uid"] != owner) {
			return readErr
		}
		return tx.Set(analytics, metrics)
	})
}

func messageByID(id string) docstore.GroupScan {
	return docstore.GroupScan{Collection: messages, Filters: []docstore.Filter{equal("id", id)}, Fields: historyScan(chatsessions.MessageScope{}).Fields, Limit: 1}
}

func (s *Store) ratingFields(owner, id string, r chatsessions.Rating, value int64) map[string]any {
	row := map[string]any{"id": id, "uid": owner, "value": value, "created_at": s.now(), "platform": r.Platform}
	for k, v := range map[string]string{"reason": r.Reason, "app_version": r.Version, "app_build": r.Build} {
		if v != "" {
			row[k] = v
		}
	}
	return row
}

func (s *Store) feedback(ctx context.Context, c apix.Call, r chatsessions.Rating, value int64) error {
	id := s.id()
	ref, err := docstore.Doc("feedback_events", id)
	if err != nil {
		return err
	}
	row := s.ratingFields(c.Tenant(), id, r, value)
	row["target_id"], row["target_kind"], row["surface"] = r.ID, "chat_message", r.Surface
	if r.Comment != "" {
		row["comment"] = r.Comment
	}
	err = s.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		rows, scanErr := tx.ScanChildren(nil, messageByID(r.ID))
		if scanErr != nil || len(rows) == 0 {
			return scanErr
		}
		if filterErr := filterSources(tx, rows); filterErr != nil {
			return filterErr
		}
		fields := rows[0].Fields
		msg, refErr := storedMessage(fields)
		if refErr != nil {
			return refErr
		}
		for _, k := range []string{"app_id", "chat_session_id", "prompt_name", "prompt_commit", "langsmith_run_id"} {
			if v := textOr(msg[k], textOr(fields[k], "")); v != "" {
				row[k] = v
			}
		}
		row["target_created_at"] = datetime(fields["created_at"])
		return nil
	})
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		return err
	}
	return s.docs.Fenced(ctx, c, c.Tenant(), func(tx *docstore.Tx) error { return tx.Create(ref, row) })
}

var notificationID = regexp.MustCompile("^notification:(?:([A-Za-z0-9_]+):)?[0-9a-fA-F-]{8,}$")

func notificationKind(fields map[string]any) string {
	key := textOr(fields["metadata"], "")
	if !strings.HasPrefix(key, "notification:") {
		meta := metadataObject(fields["metadata"])
		key = textOr(meta["continuityKey"], textOr(meta["continuity_key"], ""))
	}
	if key == "" {
		key = textOr(fields["client_message_id"], textOr(fields["clientTurnId"], ""))
	}
	matches := notificationID.FindStringSubmatch(key)
	if matches == nil {
		return ""
	}
	if matches[1] == "" {
		return "general"
	}
	return matches[1]
}

// WithLangSmith enables best-effort feedback for traced messages on the mobile endpoint.
func (s *Store) WithLangSmith(client *httpx.Client, key string) *Store {
	s.smith, s.smithKey = client, key
	return s
}

func (s *Store) submitFeedback(ctx context.Context, c apix.Call, id string, value int64) {
	var run string
	err := s.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		rows, readErr := tx.ScanChildren(nil, messageByID(id))
		if readErr != nil || len(rows) == 0 {
			return readErr
		}
		if err := filterSources(tx, rows); err != nil {
			return err
		}
		_, parseErr := storedMessage(rows[0].Fields)
		run = textOr(rows[0].Fields["langsmith_run_id"], "")
		return parseErr
	})
	if err != nil || run == "" {
		return
	}
	runID, err := uuid.Parse(run)
	if err != nil {
		return
	}
	score := json.Number("0.5")
	switch value {
	case 1:
		score = "1.0"
	case -1:
		score = "0.0"
	}
	now := isoformat(s.now())
	body := map[string]any{"run_id": runID.String(), "key": "chat_message_rating", "score": score,
		"id": s.id(), "created_at": now, "modified_at": now, "feedback_source": map[string]any{"type": "api", "metadata": map[string]any{}}}
	s.smith.Do(ctx, httpx.Request{Method: http.MethodPost, Path: "/feedback", Header: map[string]string{"x-api-key": s.smithKey}, Body: body})
}
