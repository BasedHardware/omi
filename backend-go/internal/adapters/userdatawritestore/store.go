// Package userdatawritestore implements tenant-scoped user-data transactions.
package userdatawritestore

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"path"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/userdatawrite"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

type doc = userdatawrite.Document
type command = userdatawrite.Command

// Effects receives committed keys for projection, feedback and persona work.
// Implementations must tolerate redelivery and must never run inside a transaction.
type Effects interface {
	Committed(context.Context, apix.Call, Change)
}

// Change identifies a committed write without copying content into a notification.
type Change struct {
	Operation string
	IDs       []string
	Public    bool
}

// Store requires Firestore and a clock. Cache and effect sinks are optional.
type Store struct {
	Docs    *docstore.Store
	Clock   clock.Clock
	Cache   *redisx.Client
	Effects Effects
}

type mutation struct {
	tx          *docstore.Tx
	uid, seed   string
	now         time.Time
	change      Change
	after, next string
}

func stable(seed string) string {
	b := sha256.Sum256([]byte(seed))
	b[6] = b[6]&15 | 64
	b[8] = b[8]&63 | 128
	return fmt.Sprintf("%x-%x-%x-%x-%x", b[:4], b[4:6], b[6:8], b[8:10], b[10:16])
}

// Write fences every attempt and publishes effects only after commit.
func (s Store) Write(ctx context.Context, call apix.Call, c userdatawrite.Command) (userdatawrite.Document, error) {
	m := mutation{uid: call.Tenant(), seed: call.Operation(c.Op), now: s.Clock.Now().UTC()}
	total := 0
	for {
		result, err := s.page(ctx, call, c, &m)
		if err != nil {
			return nil, err
		}
		total += len(m.change.IDs)
		if m.next == "" {
			if c.Op == "actions" {
				result["deleted_count"] = total
			}
			return result, nil
		}
		m.after = m.next
	}
}

func (s Store) page(ctx context.Context, call apix.Call, c command, m *mutation) (doc, error) {
	var result doc
	err := s.Docs.Fenced(ctx, call, m.uid, func(tx *docstore.Tx) error {
		m.tx = tx
		m.next = ""
		m.change = Change{Operation: c.Op}
		var applyErr error
		result, applyErr = m.apply(c)
		return applyErr
	})
	if err != nil {
		return nil, translate(err, c.Op)
	}
	if len(m.change.IDs) > 0 {
		if c.Op == "actions" && s.Cache != nil {
			s.invalidate(ctx, m.uid)
		}
		if s.Effects != nil {
			s.Effects.Committed(ctx, call, m.change)
		}
	}
	return result, nil
}

func translate(err error, op string) error {
	var refusal *apix.Error
	if errors.As(err, &refusal) || errors.Is(err, docstore.ErrOwnerDeleting) || errors.Is(err, context.Canceled) {
		return err
	}
	failure := userdatawrite.Refusal(503, "Service temporarily unavailable")
	if op == "visibility" {
		failure.Header = map[string]string{"Retry-After": "1"}
		var callErr *docstore.CallError
		if errors.As(err, &callErr) && callErr.Code == "Aborted" {
			failure.Status = 409
		}
	}
	return failure
}

func (s Store) invalidate(ctx context.Context, uid string) {
	key := "ail:ver:" + uid
	if _, err := s.Cache.Incr(ctx, key); err == nil {
		if _, expireErr := s.Cache.Expire(ctx, key, 7*24*time.Hour); expireErr != nil {
			return
		}
	}
}

func (m *mutation) apply(c userdatawrite.Command) (userdatawrite.Document, error) {
	switch c.Op {
	case "actions":
		return m.actions(c.ID)
	case "create":
		return m.create(c)
	case "import":
		return m.ingest(c)
	case "resolve":
		return m.resolve(c)
	case "clear", "batch", "delete":
		return m.remove(c)
	case "edit", "review", "baseline", "visibility", "read", "revert":
		return m.modify(c)
	default:
		return nil, userdatawrite.Refusal(422, "Unknown mutation")
	}
}

func (m *mutation) get(collection, id string) (doc, error) {
	ref, err := docstore.Doc("users", m.uid, collection, id)
	if err != nil {
		return nil, userdatawrite.Refusal(404, "Invalid document ID")
	}
	var d doc
	found, err := m.tx.Get(ref, &d)
	if err != nil || !found {
		return nil, err
	}
	if d["uid"] != nil && d["uid"] != m.uid {
		return nil, userdatawrite.Refusal(404, "Document not found")
	}
	return d, nil
}

func (m *mutation) save(collection, id string, d doc, create bool) error {
	ref, err := docstore.Doc("users", m.uid, collection, id)
	if err != nil {
		return err
	}
	if create {
		return m.tx.Create(ref, d)
	}
	if d == nil {
		return m.tx.Delete(ref)
	}
	return m.tx.Set(ref, d)
}

func (m *mutation) scan(collection string, filters ...docstore.Filter) ([]docstore.ScanRow, error) {
	parent, err := docstore.Doc("users", m.uid)
	if err != nil {
		return nil, err
	}
	scan := docstore.GroupScan{Collection: collection, Limit: 499, AfterPath: m.after, Fields: []string{"uid", "tier", "status"}, Filters: filters}
	rows, err := m.tx.ScanChildren(parent, scan)
	if err != nil {
		return nil, err
	}
	if len(rows) == scan.Limit {
		m.next = rows[len(rows)-1].Path
	}
	for _, row := range rows {
		if owner := row.Fields["uid"]; owner != nil && owner != m.uid {
			return nil, userdatawrite.Refusal(404, "Document not found")
		}
	}
	return rows, nil
}

func (m *mutation) actions(id string) (doc, error) {
	conv, err := m.get("conversations", id)
	if err != nil {
		return nil, err
	}
	if conv == nil || conv["deleted"] == true || playback.Quarantined(conv) {
		return nil, userdatawrite.Refusal(404, "Conversation not found")
	}
	if conv["is_locked"] == true {
		return nil, userdatawrite.Refusal(402, "A paid plan is required to access this conversation.")
	}
	rows, err := m.scan("action_items", docstore.Filter{Field: "conversation_id", Operator: "==", Value: id})
	if err != nil {
		return nil, err
	}
	for _, row := range rows {
		key := path.Base(row.Path)
		if err = m.save("action_items", key, nil, false); err != nil {
			return nil, err
		}
		m.change.IDs = append(m.change.IDs, key)
	}
	return doc{"status": "Ok", "deleted_count": len(rows)}, nil
}
