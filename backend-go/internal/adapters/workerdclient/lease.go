package workerdclient

import (
	"context"
	"errors"
	"math"
	"sync"
	"sync/atomic"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/gpufeed"
)

// Lease owns one reservation and its renewal loop.
type Lease struct {
	claim
	id           uint64
	client       *Client
	stop         context.CancelFunc
	done         chan struct{}
	used         atomic.Bool
	authorized   atomic.Bool
	checkMu      sync.Mutex
	checked      bool
	terminal     atomic.Bool
	returnUnused func()
}

func (a *Lease) heartbeat(ctx context.Context, until time.Time) (time.Time, error) {
	deadline, cancel := context.WithDeadline(ctx, until)
	defer cancel()
	var r struct {
		Version int       `json:"version"`
		Until   time.Time `json:"lease_until"`
	}
	if err := a.client.call(deadline, "heartbeat", a.fields(), &r); err != nil {
		return time.Time{}, err
	}
	now := a.client.clock.Now()
	if deadline.Err() != nil || !now.Before(until) || !now.Before(r.Until) {
		return time.Time{}, ErrLost
	}
	return r.Until, nil
}

func (a *Lease) renew(ctx context.Context, until time.Time) {
	defer close(a.done)
	defer a.stop()
	for {
		remaining := until.Sub(a.client.clock.Now())
		if remaining <= 0 {
			return
		}
		select {
		case <-ctx.Done():
			return
		case <-a.client.clock.After(min(remaining/3, 15*time.Second)):
		}
		next, err := a.heartbeat(ctx, until)
		if err != nil {
			return
		}
		until = next
	}
}

// FetchDecrypt opens only the claimed generation, bounded by the reserved PCM size.
func (a *Lease) FetchDecrypt(ctx context.Context) ([]byte, bool, error) {
	body, err := a.client.objects.Fetch(ctx, a.Owner, a.Segment, a.Item.Audio, int64(2*int(math.Round(a.Item.Seconds*16000))+44))
	return body, true, err
}

// Dispatch returns model hints without any durable identity.
func (a *Lease) Dispatch() gpufeed.Dispatch {
	return gpufeed.Dispatch{Language: a.Item.Language, LanguageReceipt: a.Item.LanguageReceipt}
}

type grant struct {
	Version int                `json:"version"`
	Allowed []string           `json:"allowed"`
	Retry   map[string]float64 `json:"retry_after"`
	Held    map[string]string  `json:"held_reason"`
}

func (a *Lease) check(ctx context.Context, action string, first bool) error {
	var r grant
	err := a.client.callAttempt(ctx, action, map[string]any{"leases": []identity{a.identity}}, &r, first)
	if err != nil {
		return err
	}
	if r.Allowed == nil || r.Retry == nil || r.Held == nil {
		return errors.New("missing admission decision")
	}
	if len(r.Allowed) == 1 && r.Allowed[0] == a.Segment && len(r.Retry)+len(r.Held) == 0 {
		return ctx.Err()
	}
	if action == "authorize" && len(r.Allowed) == 0 {
		retry, reason := r.Retry[a.Segment], r.Held[a.Segment]
		if retry >= 1 && retry <= 86400 && len(reason) <= 64 && len(r.Retry) == 1 && len(r.Held) <= 1 {
			if err := a.deferWork(ctx, retry, reason); err != nil {
				return err
			}
		}
	}
	return errors.New("compute admission refused")
}

// Authorize requests exactly one consuming grant, including across ambiguous failures.
func (a *Lease) Authorize(ctx context.Context) error {
	if !a.used.CompareAndSwap(false, true) {
		return errors.New("grant already requested")
	}
	if err := a.check(ctx, "authorize", false); err != nil {
		a.stop()
		return err
	}
	a.authorized.Store(true)
	return nil
}

// RecheckGPU revalidates a granted attempt without spending another grant.
func (a *Lease) RecheckGPU(ctx context.Context) error {
	return a.recheck(ctx, true)
}

func (a *Lease) recheck(ctx context.Context, beforeDispatch bool) error {
	// Serialize attempts even across worker revisions. Spend first-check
	// evidence before sending, including when a reply is lost.
	a.checkMu.Lock()
	defer a.checkMu.Unlock()
	first := beforeDispatch && !a.checked
	a.checked = true
	if !a.authorized.Load() || a.terminal.Load() {
		return ErrLost
	}
	if err := a.check(ctx, "recheck", first); err != nil {
		a.stop()
		return err
	}
	return nil
}

// Release stops heartbeat and waits for the renewal goroutine to exit.
func (a *Lease) Release() {
	if !a.used.Load() {
		a.returnUnused()
	}
	a.stop()
	<-a.done
}
