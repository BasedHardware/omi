package edgestore

import (
	"context"
	"errors"
	"sync"
	"sync/atomic"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// manual is a clock the test moves.
type manual struct {
	mu  sync.Mutex
	now time.Time
}

func (m *manual) Now() time.Time {
	m.mu.Lock()
	defer m.mu.Unlock()
	return m.now
}

func (m *manual) After(time.Duration) <-chan time.Time {
	ch := make(chan time.Time, 1)
	ch <- m.Now()
	return ch
}

func (m *manual) advance(d time.Duration) {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.now = m.now.Add(d)
}

// outage wraps the real store and refuses reads while down is set, and counts the reads it
// lets through. The data path is the emulator; only the outage is injected.
type outage struct {
	FlagDocs
	down  atomic.Bool
	reads atomic.Int64
}

var errOutage = errors.New("flag store unreachable")

func (o *outage) ReadGlobal(ctx context.Context, ref docstore.Ref, dst any) (bool, error) {
	if o.down.Load() {
		return false, errOutage
	}
	o.reads.Add(1)
	return o.FlagDocs.ReadGlobal(ctx, ref, dst)
}

func (o *outage) ScanGlobal(ctx context.Context, scan docstore.GroupScan) ([]docstore.ScanRow, error) {
	if o.down.Load() {
		return nil, errOutage
	}
	o.reads.Add(1)
	return o.FlagDocs.ScanGlobal(ctx, scan)
}
