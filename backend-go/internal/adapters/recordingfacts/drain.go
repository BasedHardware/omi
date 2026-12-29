// Package recordingfacts drains immutable, content-free Firestore observations.
package recordingfacts

import (
	"context"
	"errors"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/recording"
	"github.com/BasedHardware/omi/backend-go/internal/recording/rules"
)

// Drain is owned by one ticker. Each replica may see the same page.
type Drain struct {
	Clock clock.Clock
	Docs  *docstore.Store
	Queue *queue.Store
	Store recording.Outbox
	after string
}

// Pass advances even past a refused tenant. Retry from the beginning after
// reaching the end, including after a crash between SQL commit and delete.
func (d *Drain) Pass(ctx context.Context) error {
	const limit = 100
	page, err := d.Docs.ScanGroup(ctx, docstore.GroupScan{Collection: "recording_facts", Fields: []string{"conversation_id", "state", "engine", "origin_id", "expires_at"}, Limit: limit, AfterPath: d.after})
	if err != nil {
		return err
	}
	var failure error
	for _, item := range page {
		if ctx.Err() != nil {
			return ctx.Err()
		}
		if err := d.apply(ctx, item); err != nil {
			failure = err
		}
		d.after = item.Path
	}
	if len(page) < limit {
		d.after = ""
	}
	return failure
}

func (d *Drain) apply(ctx context.Context, item docstore.ScanRow) error {
	parts := strings.Split(item.Path, "/")
	if len(parts) != 4 || parts[0] != "users" || parts[2] != "recording_facts" || item.UpdateTime.IsZero() {
		return docstore.ErrPath
	}
	uid, id := parts[1], parts[3]
	ref, err := docstore.Doc("users", uid, "recording_facts", id)
	if err != nil {
		return err
	}
	cid, _ := item.Fields["conversation_id"].(string)
	tombstone, err := docstore.Doc("users", uid, docstore.ConversationTombstones, cid)
	if err != nil {
		return err
	}
	state, _ := item.Fields["state"].(string)
	engine, _ := item.Fields["engine"].(string)
	origin, _ := item.Fields["origin_id"].(string)
	expires, ok := item.Fields["expires_at"].(time.Time)
	if !ok || !rules.State(state).Valid() {
		return errors.New("invalid recording fact")
	}
	fact := recording.Fact{ID: recording.FactID(id), State: rules.State(state), At: item.UpdateTime, Engine: engine, Origin: rules.OriginID(origin), WordsRev: item.UpdateTime.UnixMicro()}
	return d.Queue.Tenant(ctx, uid, func(sc *queue.Scope) error {
		a := sc.Admitting()
		// Read the current fact and deletion marker inside the tenant fence. A
		// Firestore retry may call Deliver again, always with the same receipt.
		return d.Docs.Fenced(ctx, a, uid, func(tx *docstore.Tx) error {
			version, err := tx.GetVersion(ref, &struct{}{})
			if err != nil || !version.Equal(item.UpdateTime) {
				return err
			}
			deleted, err := tx.Get(tombstone, &struct{}{})
			if err != nil {
				return err
			}
			if !deleted && expires.After(d.Clock.Now()) {
				if err := recording.Deliver(ctx, d.Store, a, recording.SpanID(cid), fact); err != nil {
					return err
				}
			}
			return tx.DeleteAtVersion(ref, version)
		})
	})
}
