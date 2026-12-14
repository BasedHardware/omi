package main

import (
	"context"
	"errors"
	"os"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncreceipts"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

var errReceiptsReadOnly = errors.New("receipts wait never writes Firestore")

// receiptsWait serves the receipt long poll in pure Go: Redis notes and wakes, Go Batch
// session status from Postgres, sync_http_jobs receipts and the deletion recheck from
// Firestore, and receipt_long_poll from the flag store. Every other handle falls back to
// the phone's status poll against Python.
func (b *batch) receiptsWait() (apix.Unit, error) {
	if b.docs == nil {
		return synchttp.ReceiptsWaitDeclaration(), nil
	}
	// The stage prefixes the Redis keys exactly as Python's utils/sync/stage.redis_key does.
	stage := strings.ToLower(strings.TrimSpace(os.Getenv("OMI_ENV_STAGE")))
	if !slices.Contains([]string{"prod", "dev", "local", "offline"}, stage) {
		return apix.Unit{}, errors.New("OMI_ENV_STAGE must be prod, dev, local or offline for synchttp-receipts-wait")
	}
	if b.redis == nil || b.flags == nil || b.jobs == nil || b.audioPool == nil {
		return apix.Unit{}, errors.New("synchttp-receipts-wait requires Redis, the flag store and Postgres")
	}
	docs, redis := b.docs, b.redis
	store := synchttp.Fenced[*docstore.Tx]{
		Ops: syncstore.New[*docstore.Tx](docstore.Doc),
		Read: func(ctx context.Context, c apix.Call, fn func(*docstore.Tx) error) error {
			err := docs.FencedRead(ctx, c, c.Tenant(), fn)
			if errors.Is(err, docstore.ErrOwnerDeleting) {
				return synchttp.ErrDeleting
			}
			return err
		},
		Write: func(context.Context, apix.Call, func(*docstore.Tx) error) error { return errReceiptsReadOnly },
	}
	cache := synchttp.RedisCache{Stage: stage, Eval: func(ctx context.Context, c apix.Call, script, key string, args ...string) (int64, error) {
		if err := c.Err(); err != nil {
			return 0, err
		}
		v, err := redis.Do(ctx, append([]string{"EVAL", script, "1", key}, args...)...)
		return v.Int, err
	}}
	return synchttp.ReceiptsWaitUnit(synchttp.Ports{
		Store:     store,
		Cache:     cache,
		Processor: syncreceipts.Lookup{Session: sessionStatus(b.jobs, sessionstore.New(b.audioPool, b.jobs))},
		Receipts:  syncreceipts.Waiter{Redis: redis, Clock: clock.System{}, Stage: stage, Drain: b.drain},
		Gate:      syncreceipts.Gate{Snapshot: b.flags.Snapshot},
	})
}

// sessionStatus is workerd's GET /internal/batch/session-status/{handle} read
// (cmd/workerd/session_http.go), run inside the caller's tenant scope.
func sessionStatus(jobs *queue.Store, store *sessionstore.Store) func(context.Context, apix.Call, string) (synchttp.Status, error) {
	return func(ctx context.Context, c apix.Call, handle string) (synchttp.Status, error) {
		var u sessionstore.UploadStatus
		err := jobs.Tenant(ctx, c.Tenant(), func(sc *queue.Scope) error {
			var e error
			u, e = store.Status(ctx, sc.Admitting(), handle)
			return e
		})
		if errors.Is(err, session.ErrAbsent) || errors.Is(err, queue.ErrErased) {
			return synchttp.Status{}, syncreceipts.ErrNoSession
		}
		if err != nil {
			return synchttp.Status{}, err
		}
		return uploadStatus(u), nil
	}
}

func uploadStatus(u sessionstore.UploadStatus) synchttp.Status {
	poll := u.PollAfter
	s := synchttp.Status{JobID: u.JobID, State: u.Status, Files: u.Files, Segments: u.Total, Processed: u.Processed,
		Successful: u.Successful, Failed: u.Failed, Lane: u.Lane, Reason: u.Reason, Poll: &poll}
	if r := u.Result; r != nil {
		s.Result = &synchttp.Result{SpeechDetectedNoText: r.SpeechDetectedNoText, New: r.New, Updated: r.Updated,
			Failed: r.Failed, Total: r.Total, Errors: r.Errors}
	}
	return s
}
