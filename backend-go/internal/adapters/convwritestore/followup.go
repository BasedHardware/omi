package convwritestore

import (
	"context"
	"crypto/sha256"
	"fmt"
	"log/slog"
	"path"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const followups = "proactivity_items"

func (s *Store) followup(ctx context.Context, c apix.Call, task string, remove bool) {
	q := docstore.Stream{Collection: followups, Fields: []string{"item_id"}, Filters: []docstore.Filter{{Field: "source_id", Operator: "==", Value: task}}}
	if !remove {
		q.Filters = append(q.Filters, docstore.Filter{Field: "producer", Operator: "==", Value: "commitment_followup"}, docstore.Filter{Field: "state", Operator: "==", Value: "ready"}, docstore.Filter{Field: "created_at", Operator: ">=", Value: s.Clock.Now().Add(-48 * time.Hour)})
		q.Orders = []docstore.ScanOrder{{Field: "created_at", Descending: true}}
		q.Limit = 27
	}
	var ids []string
	err := s.Docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		ids = nil
		return tx.StreamChildren(q, func(row docstore.ScanRow) (bool, error) {
			id := path.Base(row.Path)
			if remove || len(id) == 32 && strings.Trim(id, "0123456789abcdef") == "" && row.Fields["item_id"] == id {
				ids = append(ids, id)
			}
			return false, nil
		})
	})
	if err != nil {
		return
	}
	for _, id := range ids {
		if err = s.outcome(ctx, c, id, task, remove); err != nil {
			slog.WarnContext(ctx, "task outcome unavailable")
			return
		}
	}
}

func (s *Store) outcome(ctx context.Context, c apix.Call, id, task string, remove bool) error {
	uid := c.Tenant()
	ref, err := docstore.Doc("users", uid, followups, id)
	if err != nil {
		return err
	}
	src, err := docstore.Doc("users", uid, "action_items", task)
	if err != nil {
		return err
	}
	return s.Docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		var item, source map[string]any
		if _, e := tx.Get(ref, &item); e != nil || item["source_kind"] != "action_item" || item["source_id"] != task {
			return e
		}
		if _, e := tx.Get(src, &source); e != nil {
			return e
		}
		visible := len(source) > 0 && source["deleted"] != true && source["is_deleted"] != true
		now := s.Clock.Now()
		if remove && !visible {
			return tx.Update(ref, map[string]any{"content": docstore.DeleteField, "updated_at": now, "state": "suppressed", "terminal_reason": "source_deleted"})
		}
		if remove || !visible || item["state"] != "ready" || item["producer"] != "commitment_followup" {
			return nil
		}
		expires, ok := item["expires_at"].(time.Time)
		if !ok || !expires.After(now) || !generationMatches(tx, uid, item["account_generation"]) {
			return nil
		}
		if !acceptFollowup(item, id, now) {
			return nil
		}
		return tx.Set(ref, item)
	})
}

func generationMatches(tx *docstore.Tx, uid string, generation any) bool {
	root, err := docstore.Doc("users", uid)
	if err != nil {
		return false
	}
	marker, err := docstore.Doc("account_deletions", uid)
	if err != nil {
		return false
	}
	var user, record map[string]any
	if _, err = tx.Get(root, &user); err != nil || len(user) == 0 {
		return false
	}
	if _, err = tx.Get(marker, &record); err != nil {
		return false
	}
	created := field(user["created_at"])
	if at, ok := user["created_at"].(time.Time); ok {
		created = strings.Replace(taskDate(at), "T", " ", 1)
	}
	return generation == fmt.Sprintf("%x", sha256.Sum256([]byte(uid+":"+created+":"+field(record["wipe_job_id"]))))
}

func acceptFollowup(item map[string]any, id string, now time.Time) bool {
	events, ok := asMap(item["outcomes"])
	if !ok || events["accepted"] != nil {
		return false
	}
	eventID := "server:" + id + ":accepted"
	for _, raw := range events {
		if ev, _ := asMap(raw); ev["event_id"] == eventID {
			return false
		}
	}
	channel := "feed"
	if anchor, ok := item["push_accepted_at"].(time.Time); ok {
		channel = "push"
		if item["delivered"] != true {
			created, valid := item["created_at"].(time.Time)
			if !valid || anchor.Sub(created) > 24*time.Hour || now.Sub(anchor) > 24*time.Hour {
				return false
			}
			item["delivered"], item["delivered_count"], item["delivered_at"] = true, 1, anchor
			item["delivery_channel"], item["delivery_surface"] = channel, "server"
		}
	}
	events["accepted"] = map[string]any{"event_id": eventID, "at": now, "source": "server", "surface": "server", "channel": channel}
	if _, exists := item["first_action"]; !exists {
		item["first_action"] = "accepted"
	}
	if _, exists := item["first_action_at"]; !exists {
		item["first_action_at"] = now
	}
	if at, ok := item["delivered_at"].(time.Time); ok && item["delivered"] == true && !at.After(now) && now.Sub(at) <= 24*time.Hour {
		item["acted_24h"], item["acted_count"] = true, 1
	}
	item["updated_at"] = now
	return true
}

func taskDate(at time.Time) string {
	layout := "2006-01-02T15:04:05-07:00"
	if at.Nanosecond() != 0 {
		layout = "2006-01-02T15:04:05.000000-07:00"
	}
	return at.UTC().Format(layout)
}
