package main

import (
	"context"
	"errors"
	"os"
	"slices"
	"strings"

	"github.com/prometheus/client_golang/prometheus"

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

var (
	errReceiptsReadOnly = errors.New("receipts wait never writes Firestore")
	errReceiptHubDown   = errors.New("receipt wake subscription not held")
)

// receiptsWait serves the receipt long poll in pure Go: Redis notes and wakes, Go Batch
// session status from Postgres, sync_http_jobs receipts and the deletion recheck from
// Firestore, and receipt_long_poll from the flag store. Every other handle falls back to
// the phone's status poll against Python.
func (b *batch) receiptsWait() (apix.Unit, error) {
	if b.docs == nil {
		return synchttp.ReceiptsWaitDeclaration(), nil
	}
	stage, err := syncStage()
	if err != nil {
		return apix.Unit{}, err
	}
	if b.redis == nil || b.flags == nil || b.jobs == nil || b.audioPool == nil || b.metrics == nil {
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
	sessions := sessionstore.New(b.audioPool, b.jobs)
	poller := syncreceipts.NewPoller(sessionFinished(sessions), clock.System{})
	hub := syncreceipts.NewHub(redis, stage, clock.System{})
	b.loops = append(b.loops, poller.Run, hub.Run)
	// Without the subscription every wait falls back: take no traffic until it is held.
	b.probes = map[string]func(context.Context) error{"receipt-hub": func(context.Context) error {
		if !hub.Subscribed() {
			return errReceiptHubDown
		}
		return nil
	}}
	fallback := prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_apid_receipt_wait_fallback_total",
		Help: "Degraded receipts/wait answers: transport (Redis lost, every job to the status poll) or limiter (poll counter failed open)."}, []string{"reason"})
	for _, reason := range []string{synchttp.FallbackTransport, synchttp.FallbackLimiter} {
		fallback.WithLabelValues(reason)
	}
	if err := b.metrics.Register(fallback); err != nil {
		return apix.Unit{}, err
	}
	return synchttp.ReceiptsWaitUnit(synchttp.Ports{
		Store:     store,
		Cache:     b.pollCache(stage),
		Processor: syncreceipts.Lookup{Session: sessionStatus(b.jobs, sessions)},
		Receipts:  syncreceipts.Waiter{Redis: redis, Hub: hub, Clock: clock.System{}, Stage: stage, Drain: b.drain, Sessions: poller},
		Gate:      syncreceipts.Gate{Snapshot: b.flags.Snapshot},
		Fallback:  func(reason string) { fallback.WithLabelValues(reason).Inc() },
	})
}

// syncStage is OMI_ENV_STAGE, which prefixes the sync Redis keys exactly as Python's
// utils/sync/stage.redis_key does.
func syncStage() (string, error) {
	stage := strings.ToLower(strings.TrimSpace(os.Getenv("OMI_ENV_STAGE")))
	if !slices.Contains([]string{"prod", "dev", "local", "offline"}, stage) {
		return "", errors.New("OMI_ENV_STAGE must be prod, dev, local or offline for the sync units")
	}
	return stage, nil
}

// pollCache charges Python's per-account poll counter, rl:[stage:]sync_job_poll:{uid}.
func (b *batch) pollCache(stage string) synchttp.RedisCache {
	redis := b.redis
	return synchttp.RedisCache{Stage: stage, Eval: func(ctx context.Context, c apix.Call, script, key string, args ...string) (int64, error) {
		if err := c.Err(); err != nil {
			return 0, err
		}
		v, err := redis.Do(ctx, append([]string{"EVAL", script, "1", key}, args...)...)
		return v.Int, err
	}}
}

// sessionFinished is the poller's one batched read: which waited session uploads are terminal.
func sessionFinished(store *sessionstore.Store) func(context.Context, []syncreceipts.Session) ([]syncreceipts.Session, error) {
	return func(ctx context.Context, waited []syncreceipts.Session) ([]syncreceipts.Session, error) {
		uploads := make([]sessionstore.Upload, len(waited))
		for i, w := range waited {
			uploads[i] = sessionstore.Upload{UID: w.Owner, Handle: w.Handle}
		}
		finished, err := store.Finished(ctx, uploads)
		out := make([]syncreceipts.Session, len(finished))
		for i, u := range finished {
			out[i] = syncreceipts.Session{Owner: u.UID, Handle: u.Handle}
		}
		return out, err
	}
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
	s := synchttp.Status{AudioDisposition: u.AudioDisposition, JobID: u.JobID, State: u.Status, Files: u.Files, Segments: u.Total, Processed: u.Processed,
		Successful: u.Successful, Failed: u.Failed, SpeechSeconds: u.SpeechSeconds, Lane: u.Lane, Reason: u.Reason, Poll: &poll}
	if r := u.Result; r != nil {
		s.Result = &synchttp.Result{AudioDisposition: r.AudioDisposition, SpeechDetectedNoText: r.SpeechDetectedNoText, New: r.New, Updated: r.Updated,
			Failed: r.Failed, Total: r.Total, Errors: r.Errors}
	}
	return s
}
