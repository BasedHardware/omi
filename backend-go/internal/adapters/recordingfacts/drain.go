// Package recordingfacts drains immutable, content-free Firestore observations.
package recordingfacts

import (
	"context"
	"crypto/rand"
	"errors"
	"strings"
	"sync"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/recording"
	"github.com/BasedHardware/omi/backend-go/internal/recording/rules"
)

// drainWorkers caps concurrent per-tenant drain goroutines per pod so bursts
// drain well above steady-state writes without saturating prod-jobs connections.
const drainWorkers = 6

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
	if len(page) == 0 {
		d.after = ""
		return nil
	}
	failure := runTenantGroups(ctx, page, drainWorkers, d.apply)
	if ctx.Err() == nil {
		if len(page) < limit {
			d.after = ""
		} else {
			d.after = page[len(page)-1].Path
		}
	}
	return failure
}

// runTenantGroups groups rows by owner uid (preserving within-tenant scan
// order), shuffles tenant groups so replicas on the same page avoid lockstep
// contention, and runs up to workers distinct tenants concurrently.
func runTenantGroups(
	ctx context.Context,
	page []docstore.ScanRow,
	workers int,
	apply func(context.Context, docstore.ScanRow) error,
) error {
	if len(page) == 0 {
		return nil
	}
	groups := groupByOwner(page)
	if len(groups) == 1 {
		return applyGroup(ctx, groups[0], apply)
	}
	shuffleGroups(groups)
	n := min(len(groups), max(1, workers))
	jobs := make(chan []docstore.ScanRow, len(groups))
	for _, g := range groups {
		jobs <- g
	}
	close(jobs)
	var (
		mu      sync.Mutex
		failure error
		wg      sync.WaitGroup
	)
	for range n {
		wg.Go(func() {
			for g := range jobs {
				if err := applyGroup(ctx, g, apply); err != nil {
					mu.Lock()
					failure = err
					mu.Unlock()
				}
			}
		})
	}
	wg.Wait()
	if ctx.Err() != nil {
		return ctx.Err()
	}
	return failure
}

func applyGroup(ctx context.Context, group []docstore.ScanRow, apply func(context.Context, docstore.ScanRow) error) error {
	var failure error
	for _, item := range group {
		if ctx.Err() != nil {
			return ctx.Err()
		}
		if err := apply(ctx, item); err != nil {
			failure = err
		}
	}
	return failure
}

func shuffleGroups(groups [][]docstore.ScanRow) {
	var b [1]byte
	for i := len(groups) - 1; i > 0; i-- {
		if _, err := rand.Read(b[:]); err != nil {
			return
		}
		j := int(b[0]) % (i + 1)
		groups[i], groups[j] = groups[j], groups[i]
	}
}

func groupByOwner(page []docstore.ScanRow) [][]docstore.ScanRow {
	index := make(map[string]int, len(page))
	groups := make([][]docstore.ScanRow, 0, len(page))
	for _, item := range page {
		parts := strings.Split(item.Path, "/")
		if len(parts) != 4 || parts[0] != "users" || parts[2] != "recording_facts" {
			// Malformed paths run in their own single-item slot so apply returns ErrPath.
			groups = append(groups, []docstore.ScanRow{item})
			continue
		}
		uid := parts[1]
		if pos, ok := index[uid]; ok {
			groups[pos] = append(groups[pos], item)
		} else {
			index[uid] = len(groups)
			groups = append(groups, []docstore.ScanRow{item})
		}
	}
	return groups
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
