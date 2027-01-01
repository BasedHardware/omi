package voiceproxystore

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/voiceproxy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const releaseTTL = 60 * time.Second

// Releases caches the ordered live releases from customer Firestore.
type Releases struct {
	docs     *docstore.Store
	clock    clock.Clock
	rejected func()
	lock     chan struct{}
	next     time.Time
	last     []voiceproxy.Release
}

// NewReleases takes the customer store and a counter callback invoked once per
// invalid document encountered on a refresh.
func NewReleases(docs *docstore.Store, c clock.Clock, rejected func()) (*Releases, error) {
	if docs == nil || c == nil || rejected == nil {
		return nil, errors.New("voiceproxystore: the customer store, clock, and rejection counter are required")
	}
	return &Releases{docs: docs, clock: c, rejected: rejected, lock: make(chan struct{}, 1)}, nil
}

// Live retries cold failures on the next request and refreshes a snapshot once per window. A failed scan never publishes a
// partial list or discards the last complete list, including a valid empty list.
func (r *Releases) Live(ctx context.Context, call apix.Call) ([]voiceproxy.Release, error) {
	select {
	case <-ctx.Done():
		return nil, ctx.Err()
	case r.lock <- struct{}{}:
	}
	defer func() { <-r.lock }()
	if err := ctx.Err(); err != nil {
		return nil, err
	}
	if err := call.Err(); err != nil {
		return nil, err
	}
	now := r.clock.Now()
	if !now.Before(r.next) {
		next, err := r.scan(ctx)
		if ctx.Err() != nil {
			return nil, ctx.Err()
		}
		if err != nil && r.last == nil {
			return nil, err
		}
		r.next = now.Add(releaseTTL)
		if err == nil {
			r.last = next
		}
	}
	return r.last, nil
}

func (r *Releases) scan(ctx context.Context) ([]voiceproxy.Release, error) {
	const pageSize = 500
	var after docstore.ScanRow
	live := make([]voiceproxy.Release, 0)
	for {
		rows, err := r.docs.DesktopReleases(ctx, pageSize, after)
		if err != nil {
			return nil, err
		}
		for _, row := range rows {
			release, isLive, valid := decodeRelease(row.Fields)
			if !valid {
				r.rejected()
			} else if isLive {
				live = append(live, release)
			}
		}
		if len(rows) < pageSize {
			return live, nil
		}
		after = rows[len(rows)-1]
	}
}

// PublicReleases bypasses the appcast cache so a rollback is visible immediately.
type PublicReleases struct{ Docs *docstore.Store }

// Live returns only the first eligible stable build in the snapshot.
func (r PublicReleases) Live(ctx context.Context, call apix.Call) ([]voiceproxy.Release, error) {
	if err := call.Err(); err != nil {
		return nil, err
	}
	var stable []voiceproxy.Release
	err := r.Docs.StreamDesktopReleases(ctx, func(fields map[string]any) {
		if len(stable) != 0 {
			return
		}
		release, live, valid := decodeRelease(fields)
		if valid && live && release.Channel == "stable" {
			stable = append(stable, release)
		}
	})
	return stable, err
}
