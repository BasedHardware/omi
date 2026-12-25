// Package gpufeed schedules a finite window of candidate references. Only the
// event loop mutates a Feed. Payloads never enter the durable queue.
package gpufeed

import (
	"errors"
	"slices"
	"time"
)

// BytesPerSecond is 16 kHz, mono, signed little-endian PCM16.
const BytesPerSecond = 32000

// MaxBatchUnits is the maximum number of units in one model flight.
const MaxBatchUnits = 8

// Unit contains opaque, local handles. The input order is the owner's order.
type Unit struct {
	ID      uint64
	Owner   uint64
	Samples int
	Fresh   bool
}

// Limits bound preparing + ready audio, independently of busy GPU slots.
type Limits struct {
	AudioSeconds, Bytes, AheadPerConsumer, BatchSize int
	MaxAge                                           time.Duration
}

// DefaultLimits matches the pipeline's 1800s lookahead. The age and depth
// are prototype settings, not live lease or authorization policy.
func DefaultLimits() Limits {
	return Limits{1800, 1800 * BytesPerSecond, 3 * MaxBatchUnits, MaxBatchUnits, 15 * time.Second}
}

type entry struct {
	Unit
	pcm     []byte
	readyAt time.Time
	running bool
}

// Feed owns reservations from claim through terminal disposition.
type Feed struct {
	limits                             Limits
	pending                            []Unit
	active                             []*entry
	consumers, busy, running, reserved int
}

// New validates the window before making any claim.
func New(units []Unit, consumers int, limits Limits) (*Feed, error) {
	if limits.BatchSize < 1 || limits.BatchSize > MaxBatchUnits || consumers < 1 || limits.AheadPerConsumer < 1 || limits.MaxAge <= 0 || limits.AudioSeconds < 1 || limits.AudioSeconds > 1800 || limits.Bytes < 2 {
		return nil, errors.New("invalid credits")
	}
	seen := make(map[uint64]bool)
	for _, u := range units {
		if u.ID == 0 || u.Owner == 0 || seen[u.ID] || u.Samples <= 0 ||
			u.Samples > limits.Bytes/2 || u.Samples > limits.AudioSeconds*(BytesPerSecond/2) {
			return nil, errors.New("invalid or oversized unit")
		}
		seen[u.ID] = true
	}
	return &Feed{pending: append([]Unit(nil), units...), consumers: consumers, limits: limits}, nil
}

// Done reports whether every candidate has a terminal disposition.
func (f *Feed) Done() bool { return len(f.pending)+len(f.active) == 0 }

// Claim spends a live consumer's prefetch credit and reserves the exact PCM
// size *before* I/O. A slow owner cannot block other owners. Prefer fresh
// owner heads, even if the cold backlog would otherwise consume every credit.
func (f *Feed) Claim() (Unit, bool) {
	if len(f.active)-f.running >= f.consumers*f.limits.AheadPerConsumer {
		return Unit{}, false
	}
	seen := make(map[uint64]bool)
	for _, a := range f.active {
		seen[a.Owner] = true
	}
	best := -1
	for i, u := range f.pending {
		if seen[u.Owner] {
			continue
		}
		seen[u.Owner] = true
		if f.reserved+2*u.Samples > min(f.limits.Bytes, f.limits.AudioSeconds*BytesPerSecond) {
			continue
		}
		if best < 0 {
			best = i
		}
		if u.Fresh {
			best = i
			break
		}
	}
	if best < 0 {
		return Unit{}, false
	}
	u := f.pending[best]
	f.pending = slices.Delete(f.pending, best, best+1)
	f.active = append(f.active, &entry{Unit: u})
	f.reserved += 2 * u.Samples
	return u, true
}

// Ready enqueues only a validated and authorized payload.
func (f *Feed) Ready(id uint64, pcm []byte, at time.Time) {
	for _, a := range f.active {
		if a.ID == id {
			a.pcm = pcm
			a.readyAt = at
			return
		}
	}
}

// Expired returns a queued unit to drop, and the next wake-up for the age guard.
func (f *Feed) Expired(now time.Time) (uint64, time.Duration) {
	wake := f.limits.MaxAge
	for _, a := range f.active {
		if a.pcm == nil {
			continue
		}
		left := a.readyAt.Add(f.limits.MaxAge).Sub(now)
		if left <= 0 {
			return a.ID, 0
		}
		wake = min(wake, left)
	}
	return 0, wake
}

func bucket(u Unit) int { return (u.Samples - 1) / (30 * 16000) }

// Within a priority class, serve the oldest first once it has spent half
// the age budget waiting. A continuous stream of short clips must not starve
// earlier long clips.
func (f *Feed) before(a, b *entry, now time.Time) bool {
	if a.Fresh != b.Fresh {
		return a.Fresh
	}
	oldest := a.readyAt
	if b.readyAt.Before(oldest) {
		oldest = b.readyAt
	}
	if now.Sub(oldest) >= f.limits.MaxAge/2 {
		return a.readyAt.Before(b.readyAt)
	}
	return bucket(a.Unit) < bucket(b.Unit)
}

// Take steals from the shared ready set, preferring fresh then short buckets,
// FIFO within a bucket. Reserve the last free slot while a fresh head prepares.
func (f *Feed) Take(now time.Time) []uint64 {
	if f.busy >= f.consumers {
		return nil
	}
	var ids []uint64
	for len(ids) < f.limits.BatchSize {
		best := f.next(now)
		if best == nil {
			break
		}
		best.running = true
		f.running++
		f.reserved -= len(best.pcm)
		best.pcm = nil
		ids = append(ids, best.ID)
	}
	if len(ids) > 0 {
		f.busy++
	}
	return ids
}

func (f *Feed) next(now time.Time) *entry {
	var best *entry
	freshPending := false
	for _, a := range f.active {
		if a.running {
			continue
		}
		freshPending = freshPending || a.Fresh
		if a.pcm == nil {
			continue
		}
		if best == nil || f.before(a, best, now) {
			best = a
		}
	}
	free := f.consumers - f.busy
	if best == nil || free <= 0 || (free == 1 && f.consumers > 1 && freshPending && !best.Fresh) {
		return nil
	}
	return best
}

// ReleaseSlot returns one drained flight's credit, retiring broken connections.
func (f *Feed) ReleaseSlot(retire bool) {
	f.busy--
	if retire {
		f.consumers--
	}
}

// Finish releases an owner only after a terminal event.
func (f *Feed) Finish(id uint64) {
	for i, a := range f.active {
		if a.ID != id {
			continue
		}
		if a.running {
			f.running--
		} else {
			f.reserved -= 2 * a.Samples
		}
		f.active = slices.Delete(f.active, i, i+1)
		return
	}
}
