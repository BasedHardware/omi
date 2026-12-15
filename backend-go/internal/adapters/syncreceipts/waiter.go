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

// Window is the Python bound (routers/sync.py) on the wait for a published completion.
const Window = 20 * time.Second

// Waiter reads and waits for the completion notes the worker leaves for each job
// (database/sync_jobs.py leave_receipt_note, then publish on the owner's channel).
type Waiter struct {
	// Redis reads the notes; Hub holds the instance's one subscription for the wakes.
	Redis *redisx.Client
	Hub   *Hub
	Clock clock.Clock
	// Stage prefixes keys outside prod, as Python's sync_stage.redis_key does.
	Stage string
	// Drain closes when the instance starts shutting down: an open wait then answers at once
	// so it ends before the shutdown deadline, and the phone waits on another replica.
	// Nil never drains.
	Drain <-chan struct{}
	// Window overrides the published-completion window; zero is the Python bound.
	Window time.Duration
	// Sessions, when set, also wakes the wait when a named Go Batch session handle finishes:
	// workerd leaves no Redis note or wake for those. Its Run must be running.
	Sessions *Poller
}

var _ api.ReceiptWaiter = Waiter{}

// errUnavailable answers 503: the waiter is misconfigured or Redis refused the note read.
var errUnavailable = errors.New("syncreceipts: receipt waiter unavailable")

func (w Waiter) key(name string) string {
	if w.Stage != "" && w.Stage != "prod" {
		return w.Stage + ":" + name
	}
	return name
}

// Wait registers with the hub before reading notes, so a job that finishes in between is
// seen either as a note or as a wake. It returns the jobs with a note, or else the first job
// published within the window or the Go Batch session handles the poller finds finished, or
// nothing when the window ends, the instance drains or the request ends. A Redis transport
// failure, including a hub that is not subscribed or loses its connection, is
// api.ErrTransportDown.
func (w Waiter) Wait(ctx context.Context, c apix.Call, ids []string) ([]string, error) {
	if w.Redis == nil || w.Hub == nil || w.Clock == nil {
		return nil, errUnavailable
	}
	owner := c.Tenant()
	wake, ok := w.Hub.watch(owner, ids)
	if !ok {
		return w.failed(ctx, api.ErrTransportDown)
	}
	defer w.Hub.leave(owner, wake)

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

	var sessions <-chan []string
	if handles := slices.DeleteFunc(slices.Clone(ids), func(id string) bool { return !SessionHandle(id) }); w.Sessions != nil && len(handles) > 0 {
		finished, stop := w.Sessions.watch(owner, handles)
		defer stop()
		sessions = finished
	}
	window := w.Window
	if window <= 0 {
		window = Window
	}
	timeout := w.Clock.After(window)
	select {
	case finished := <-sessions:
		return finished, nil
	case id := <-wake.woke:
		return []string{id}, nil
	case <-wake.down:
		return w.failed(ctx, api.ErrTransportDown)
	case <-timeout:
		return []string{}, nil
	case <-w.Drain:
		return []string{}, nil
	case <-ctx.Done():
		return []string{}, nil
	}
}

// failed maps a Redis failure. An ended request answers nothing; a lost or missing hub
// subscription or a transient transport failure hands every job to the status poll; a
// refused command is the waiter being unavailable (503).
func (w Waiter) failed(ctx context.Context, err error) ([]string, error) {
	select {
	case <-ctx.Done():
		return []string{}, nil
	default:
	}
	if errors.Is(err, api.ErrTransportDown) {
		return nil, err
	}
	callErr, ok := errors.AsType[*redisx.CallError](err)
	if !ok || callErr.Kind != redisx.KindTransient {
		return nil, errUnavailable
	}
	return nil, api.ErrTransportDown
}
