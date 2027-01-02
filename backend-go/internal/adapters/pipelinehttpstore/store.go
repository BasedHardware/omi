// Package pipelinehttpstore owns the Firestore transitions for the dark task handlers.
package pipelinehttpstore

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"errors"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/pipelinehttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

type row = map[string]any

// Store binds durable operations to the clock, deletion fence and Redis lock.
type Store struct {
	Compute                  ComputePolicy
	DB                       *docstore.Store
	Redis                    *redisx.Client
	Clock                    clock.Clock
	CursorKey                []byte
	MaxAttempts              int64
	FreshQueue, PrimaryQueue string
	DemoteAfter              time.Duration
}
type ownerGuard struct {
	live  docstore.Live
	owner string
}

func (g ownerGuard) Tenant() string { return g.owner }
func (g ownerGuard) Err() error     { return g.live.Err() }
func text(v any) string             { s := as[string](v); return s }
func number(v any) float64 {
	switch n := v.(type) {
	case float64:
		return n
	case int64:
		return float64(n)
	case time.Time:
		return seconds(n)
	}
	return 0
}

func seconds(t time.Time) float64 { return float64(t.UnixMicro()) / 1e6 }
func token() string               { var b [16]byte; rand.Read(b[:]); return hex.EncodeToString(b[:]) }
func ownerOf(m row) string {
	if uid := text(m["uid"]); uid != "" {
		return uid
	}
	if v := text(m["owner_id"]); v != "" {
		return v
	}
	return text(as[row](m["item"])["owner_id"])
}

// lookup projects only routing fields. Start just before the final rune,
// then stop at the first key at or beyond the requested document.
// The transaction must independently revalidate the exact owner.
func (s Store) lookup(ctx context.Context, collection, id string) (row, error) {
	path := collection + "/" + id
	scan := docstore.GroupScan{Collection: collection, Fields: []string{"uid", "owner_id", "item.owner_id", "finalization_engine", "finalization_owner_epoch"}, Limit: 8}
	scan.AfterPath = before(collection, id)
	for {
		docs, err := s.DB.ScanCollection(ctx, scan)
		if err != nil {
			return nil, err
		}
		for _, doc := range docs {
			if doc.Path == path {
				return doc.Fields, nil
			}
			if doc.Path > path {
				return row{}, nil
			}
			scan.AfterPath = doc.Path
		}
		if len(docs) < scan.Limit {
			return row{}, nil
		}
	}
}

// Re-read the owner in the transaction. The initial lookup is only a routing hint.
func (s Store) fenced(ctx context.Context, c apix.Call, uid string, ref docstore.Ref, fn func(*docstore.Tx, row) error) error {
	if uid == "" || c.Principal().Class != apix.AuthInternalOIDC {
		return docstore.ErrOwnerMismatch
	}
	return s.DB.Fenced(ctx, ownerGuard{c, uid}, uid, func(tx *docstore.Tx) error {
		var m row
		found, err := tx.Get(ref, &m)
		if err != nil {
			return err
		}
		if !found || ownerOf(m) != uid {
			return docstore.ErrOwnerMismatch
		}
		if m["shadow"] == true && as[row](m["item"]) != nil {
			if e := privacy(tx, uid, as[row](m["item"])); e != nil {
				return e
			}
		}
		if source := text(m["capture_source_conversation_id"]); source != "" {
			if e := privacy(tx, uid, row{"conversation_id": source}); e != nil {
				return e
			}
		}
		if err = privacy(tx, uid, m); err != nil {
			return err
		}
		return fn(tx, m)
	})
}

func privacy(tx *docstore.Tx, uid string, m row) error {
	ref, err := docstore.Doc("batch_pipeline_privacy", digest(uid))
	if err != nil {
		return err
	}
	var authority row
	if _, err = tx.Get(ref, &authority); err != nil {
		return err
	}
	if authority["blocked"] == true || authority["purging"] == true || m["privacy_generation"] != nil && number(m["privacy_generation"]) != number(authority["generation"]) {
		return docstore.ErrOwnerDeleting
	}
	if cid := text(m["conversation_id"]); cid != "" {
		doc, e := docstore.Doc("users", uid, "conversations", cid)
		if e != nil {
			return e
		}
		var data row
		if _, e = tx.Get(doc, &data); e != nil {
			return e
		}
		tombstone, e := docstore.Doc("users", uid, "deleted_conversations", cid)
		if e != nil {
			return e
		}
		var deleted row
		exists, e := tx.Get(tombstone, &deleted)
		if e != nil {
			return e
		}
		if exists || data["deleted"] == true {
			return docstore.ErrOwnerDeleting
		}
	}
	return nil
}

func blocked(err error) bool {
	return errors.Is(err, docstore.ErrOwnerDeleting) || errors.Is(err, docstore.ErrOwnerMismatch)
}

func jobs(stage string) string { return "batch_pipeline_" + stage + "_jobs" }
func action(w pipelinehttp.Work) string {
	return strings.TrimPrefix(w.Action, "/v2/batch-pipeline/")
}

func as[T any](v any) T {
	if value, ok := v.(T); ok {
		return value
	}
	var zero T
	return zero
}

func before(collection, id string) string {
	prefix := []rune(id)
	if n := len(prefix) - 1; n >= 0 && prefix[n] > 1 {
		prefix[n]--
		if prefix[n] == '/' || prefix[n] == 0xdfff {
			prefix = prefix[:n]
		}
		key := string(prefix)
		if key != "" && key != "." && key != ".." && !strings.Contains(key, "/") {
			return collection + "/" + key
		}
	}
	return ""
}
