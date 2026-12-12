// Package syncreceipts implements synchttp.ReceiptWaiter on Redis: the long poll behind
// POST /v2/sync-local-files/receipts/wait (Python routers/sync.py _wait_for_sync_receipts).
package syncreceipts

import (
	"context"
	"errors"
	"slices"
	"time"

	api "github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// The Python waiter's bounds (routers/sync.py).
const (
	// AckTimeout bounds the subscription confirmation.
	AckTimeout = 3 * time.Second
	// Window bounds the wait for a published completion.
	Window = 20 * time.Second
)

// Waiter reads and waits for the completion notes the worker leaves for each job
// (database/sync_jobs.py leave_receipt_note, then publish on the owner's channel).
type Waiter struct {
	Redis *redisx.Client
	Clock clock.Clock
	// Stage prefixes keys outside prod, as Python's sync_stage.redis_key does.
	Stage string
	// Drain closes when the instance starts shutting down: an open wait then answers at once
	// so it ends before Cloud Run's shutdown deadline, and the phone waits on another replica.
	// Nil never drains.
	Drain <-chan struct{}
	// Window overrides the published-completion window; zero is the Python bound.
	Window time.Duration
}

var _ api.ReceiptWaiter = Waiter{}

// errUnavailable answers 503: the waiter is misconfigured or cannot confirm its subscription.
var errUnavailable = errors.New("syncreceipts: receipt waiter unavailable")

func (w Waiter) key(name string) string {
	if w.Stage != "" && w.Stage != "prod" {
		return w.Stage + ":" + name
	}
	return name
}

// Wait subscribes to the owner's channel before reading notes, so a job that finishes in
// between is seen either as a note or as a message. It returns the jobs with a note, or else
// the first job published within the window, or nothing when the window ends, the instance
// drains or the request ends. A Redis transport failure is api.ErrTransportDown.
func (w Waiter) Wait(ctx context.Context, c apix.Call, ids []string) ([]string, error) {
	if w.Redis == nil || w.Clock == nil {
		return nil, errUnavailable
	}
	owner := c.Tenant()
	ack, cancel := context.WithTimeout(ctx, AckTimeout)
	sub, err := w.Redis.Subscribe(ack, w.key("sync_receipt_ready:"+owner))
	cancel()
	if err != nil {
		return w.failed(ctx, err)
	}
	defer sub.Close()

	args := make([]string, 0, len(ids)+1)
	args = append(args, "MGET")
	for _, id := range ids {
		args = append(args, w.key("sync_receipt_done:"+owner+":"+id))
	}
	notes, err := w.Redis.Do(ctx, args...)
	if err != nil {
		return w.failed(ctx, err)
	}
	if len(notes.Items) != len(ids) {
		return nil, errors.New("syncreceipts: note read shape")
	}
	ready := []string{}
	for i, note := range notes.Items {
		if !note.Nil && note.Str != "" {
			ready = append(ready, ids[i])
		}
	}
	if len(ready) > 0 {
		return ready, nil
	}

	window := w.Window
	if window <= 0 {
		window = Window
	}
	timeout := w.Clock.After(window)
	for {
		select {
		case id := <-sub.Messages():
			if slices.Contains(ids, id) {
				return []string{id}, nil
			}
		case <-sub.Done():
			return w.failed(ctx, sub.Err())
		case <-timeout:
			return []string{}, nil
		case <-w.Drain:
			return []string{}, nil
		case <-ctx.Done():
			return []string{}, nil
		}
	}
}

// failed maps a Redis failure. An ended request answers nothing; a missing subscription
// confirmation or a refused command is the waiter being unavailable (503); any other transport
// failure hands every job to the status poll.
func (w Waiter) failed(ctx context.Context, err error) ([]string, error) {
	select {
	case <-ctx.Done():
		return []string{}, nil
	default:
	}
	callErr, ok := errors.AsType[*redisx.CallError](err)
	if !ok || callErr.Kind != redisx.KindTransient || callErr.Code == "subscribe_ack" {
		return nil, errUnavailable
	}
	return nil, api.ErrTransportDown
}
