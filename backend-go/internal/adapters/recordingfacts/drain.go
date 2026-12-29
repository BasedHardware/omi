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

type delivery struct {
	uid, cid       string
	ref, tombstone docstore.Ref
	fact           recording.Fact
	expires        time.Time
}

func decode(item docstore.ScanRow) (delivery, error) {
	parts := strings.Split(item.Path, "/")
	if len(parts) != 4 || parts[0] != "users" || parts[2] != "recording_facts" || item.UpdateTime.IsZero() {
		return delivery{}, docstore.ErrPath
	}
	uid, id := parts[1], parts[3]
	ref, err := docstore.Doc("users", uid, "recording_facts", id)
	if err != nil {
		return delivery{}, err
	}
	cid, hasCID := item.Fields["conversation_id"].(string)
	state, hasState := item.Fields["state"].(string)
	engine, hasEngine := item.Fields["engine"].(string)
	origin, hasOrigin := item.Fields["origin_id"].(string)
	expires, hasExpiry := item.Fields["expires_at"].(time.Time)
	if !hasCID || !hasState || !hasEngine || !hasExpiry || !rules.State(state).Valid() ||
		(engine != "go" && engine != "python") || (!hasOrigin && item.Fields["origin_id"] != nil) {
		return delivery{}, errors.New("invalid recording fact")
	}
	tombstone, err := docstore.Doc("users", uid, docstore.ConversationTombstones, cid)
	if err != nil {
		return delivery{}, err
	}
	fact := recording.Fact{ID: recording.FactID(id), State: rules.State(state), At: item.UpdateTime, Engine: engine, Origin: rules.OriginID(origin), WordsRev: item.UpdateTime.UnixMicro()}
	return delivery{uid: uid, cid: cid, ref: ref, tombstone: tombstone, fact: fact, expires: expires}, nil
}

func (d *Drain) apply(ctx context.Context, item docstore.ScanRow) error {
	entry, err := decode(item)
	if err != nil {
		return err
	}
	return d.Queue.Tenant(ctx, entry.uid, func(sc *queue.Scope) error {
		a := sc.Admitting()
		// Keep the SQL call outside Firestore's retryable callbacks. The queue
		// fence spans all three steps and SQL rechecks conversation purges.
		var present, deleted bool
		err := d.Docs.FencedRead(ctx, a, entry.uid, func(tx *docstore.Tx) error {
			version, readErr := tx.GetVersion(entry.ref, &struct{}{})
			present = version.Equal(item.UpdateTime)
			if readErr != nil || !present {
				return readErr
			}
			deleted, readErr = tx.Get(entry.tombstone, &struct{}{})
			return readErr
		})
		if err != nil || !present {
			return err
		}
		if !deleted && entry.expires.After(d.Clock.Now()) {
			if err := recording.Deliver(ctx, d.Store, a, recording.SpanID(entry.cid), entry.fact); err != nil {
				return err
			}
		}
		return d.Docs.Fenced(ctx, a, entry.uid, func(tx *docstore.Tx) error {
			version, err := tx.GetVersion(entry.ref, &struct{}{})
			if err != nil || !version.Equal(item.UpdateTime) {
				return err
			}
			return tx.DeleteAtVersion(entry.ref, version)
		})
	})
}
