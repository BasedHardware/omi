// Package integrationstailstore implements fenced Firestore mutations and Redis OAuth state.
package integrationstailstore

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"path"
	"time"

	tail "github.com/BasedHardware/omi/backend-go/internal/api/integrationstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

// Store is configured by the future composition root. ClientID and Callback
// must only be supplied when the exchange provider is configured.
type Store struct {
	Docs                       *docstore.Store
	Redis                      *redisx.Client
	ClientID, Callback, Scopes string
}
type fields = map[string]any

func (s Store) integration(ctx context.Context, l docstore.Live, key string, data fields, now time.Time) error {
	uid := l.Tenant()
	ref, err := docstore.Doc("users", uid, "integrations", key)
	if err != nil {
		return err
	}
	return s.Docs.Fenced(ctx, l, uid, func(tx *docstore.Tx) error {
		var old fields
		found, e := tx.Get(ref, &old)
		if e != nil {
			return e
		}
		data["updated_at"] = now
		delete(data, "created_at")
		if !found {
			data["created_at"] = now
		}
		if e = tx.Merge(ref, data); e != nil || key != "x" {
			return e
		}
		reg, e := docstore.Doc("x_connector_users", uid)
		if e != nil {
			return e
		}
		if data["connected"] == false {
			return tx.Delete(reg)
		}
		return tx.Merge(reg, fields{"uid": uid, "updated_at": now})
	})
}

// Onboard preserves unrelated integration fields.
func (s Store) Onboard(ctx context.Context, c apix.Call, skip bool, now time.Time) error {
	data := fields{"onboarding_skipped": skip}
	if !skip {
		data["reauth_required"] = false
		data["reauth_reason"] = nil
	}
	return s.integration(ctx, c, "google_calendar", data, now)
}

// Select never recreates an absent user.
func (s Store) Select(ctx context.Context, c apix.Call, account string, ids []string) error {
	ref, err := docstore.Doc("users", c.Tenant())
	if err != nil {
		return err
	}
	key := fmt.Sprintf("google_calendar_read_selections.%x", sha256.Sum256([]byte(account)))
	return s.Docs.Fenced(ctx, c, c.Tenant(), func(tx *docstore.Tx) error { return tx.Update(ref, fields{key: ids}) })
}
func meetingID(uid string, m tail.Meeting) string {
	h := sha256.Sum256([]byte("user:" + uid + ":calendar_meeting:" + m.Source + ":" + m.ID))
	h[6] = h[6]&15 | 64
	h[8] = h[8]&63 | 128
	return fmt.Sprintf("%x-%x-%x-%x-%x", h[:4], h[4:6], h[6:8], h[8:10], h[10:16])
}

// Upsert keeps legacy document IDs and restores tombstoned meetings.
func (s Store) Upsert(ctx context.Context, c apix.Call, m tail.Meeting, now time.Time) (string, error) {
	root, err := docstore.Doc("users", c.Tenant())
	if err != nil {
		return "", err
	}
	var id string
	owner := c.Tenant()
	err = s.Docs.Fenced(ctx, c, owner, func(tx *docstore.Tx) error {
		rows, e := tx.ScanChildren(root, docstore.GroupScan{Collection: "meetings", Fields: []string{"calendar_source"}, Limit: 1, Filters: []docstore.Filter{
			{Field: "calendar_source", Operator: "==", Value: m.Source}, {Field: "calendar_event_id", Operator: "==", Value: m.ID}}})
		if e != nil {
			return e
		}
		id = meetingID(owner, m)
		data := fields{"calendar_source": m.Source, "calendar_event_id": m.ID, "title": m.Title, "platform": m.Platform, "meeting_link": m.Link,
			"start_time": m.Start.Time, "end_time": m.End.Time, "duration_minutes": int(m.End.Sub(m.Start.Time) / time.Minute), "notes": m.Notes,
			"participants": m.Participants, "participant_sources": nil, "synced_at": now, "removed_at": nil}
		if len(rows) > 0 {
			id = path.Base(rows[0].Path)
		} else {
			data["created_at"] = now
		}
		ref, e := docstore.Doc("users", owner, "meetings", id)
		if e != nil {
			return e
		}
		return tx.Merge(ref, data)
	})
	var failure *docstore.CallError
	if errors.As(err, &failure) && failure.Kind == docstore.KindTransient {
		err = &apix.Error{Status: 503, Reason: "integration_rejected", Detail: "Calendar meeting storage is temporarily unavailable. Retry with the same event ID and source.", Header: map[string]string{"Retry-After": "1"}}
	}
	return id, err
}

func window(collection, key string, start, end time.Time, projection ...string) docstore.GroupScan {
	return docstore.GroupScan{Collection: collection, Fields: projection, Limit: 500, Orders: []docstore.ScanOrder{{Field: key}}, Filters: []docstore.Filter{
		{Field: key, Operator: ">=", Value: start}, {Field: key, Operator: "<=", Value: end}}}
}

// Coverage reads only the time bounds and the flags that hide a conversation.
func (s Store) Coverage(ctx context.Context, c apix.Call, start, end time.Time) ([]tail.Interval, error) {
	root, err := docstore.Doc("users", c.Tenant())
	if err != nil {
		return nil, err
	}
	var out []tail.Interval
	err = s.Docs.FencedRead(ctx, c, c.Tenant(), func(tx *docstore.Tx) error {
		rows, e := tx.ScanChildren(root, window("conversations", "started_at", start, end, "started_at", "finished_at", "discarded", "deleted", "pre_pairing_quarantined", "home_hidden_reason"))
		if e != nil {
			return e
		}
		out = nil
		for _, row := range rows {
			a, aok := row.Fields["started_at"].(time.Time)
			b, bok := row.Fields["finished_at"].(time.Time)
			if aok && bok && b.After(a) && row.Fields["discarded"] != true && row.Fields["deleted"] != true && !playback.Quarantined(row.Fields) {
				out = append(out, tail.Interval{Start: a, End: b})
			}
		}
		return nil
	})
	return out, err
}

// Reconcile commits each page independently. Retries skip existing tombstones.
func (s Store) Reconcile(ctx context.Context, c apix.Call, r tail.Snapshot, now time.Time) (int, error) {
	root, err := docstore.Doc("users", c.Tenant())
	if err != nil {
		return 0, err
	}
	live := map[string]bool{}
	for _, id := range r.Live {
		live[id] = true
	}
	scan := window("meetings", "start_time", r.Start.Time, r.End.Time, "start_time", "calendar_source", "calendar_event_id", "removed_at")
	total := 0
	for {
		var rows []docstore.ScanRow
		var n int
		owner := c.Tenant()
		err = s.Docs.Fenced(ctx, c, owner, func(tx *docstore.Tx) error {
			var e error
			rows, e = tx.ScanChildren(root, scan)
			if e != nil {
				return e
			}
			n, e = tombstone(tx, owner, r.Source, rows, live, now)
			return e
		})
		if err != nil {
			return total, err
		}
		total += n
		if len(rows) < scan.Limit {
			return total, nil
		}
		scan, err = scan.AfterRow(rows[len(rows)-1])
		if err != nil {
			return total, err
		}
	}
}
func tombstone(tx *docstore.Tx, uid, source string, rows []docstore.ScanRow, live map[string]bool, now time.Time) (int, error) {
	n := 0
	for _, row := range rows {
		id, ok := row.Fields["calendar_event_id"].(string)
		if !ok || row.Fields["calendar_source"] != source || row.Fields["removed_at"] != nil || live[id] {
			continue
		}
		ref, err := docstore.Doc("users", uid, "meetings", path.Base(row.Path))
		if err != nil {
			return n, err
		}
		if err = tx.Update(ref, fields{"removed_at": now}); err != nil {
			return n, err
		}
		n++
	}
	return n, nil
}
