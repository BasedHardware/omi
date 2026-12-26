package sessionprivacy

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// WaitReason is why an unfinished cleanup has not erased yet.
type WaitReason string

const (
	// WaitPending is work not tried yet, or waiting out a lease.
	WaitPending WaitReason = "pending"
	// WaitHeld is an active legal hold.
	WaitHeld WaitReason = "held"
	// WaitOwnerDeleting is an account deletion that can still be cancelled or has not finished.
	WaitOwnerDeleting WaitReason = "owner_deleting"
	// WaitRestore is a live conversation. Its session still has to be returned to work.
	WaitRestore WaitReason = "restore"
	// WaitNoList is an end of a term while nobody has sent the list of accounts to keep.
	WaitNoList WaitReason = "no_list"
	// WaitMarkGone is an end of a term whose deletion mark is gone, so nobody knows whether an operator opened it.
	WaitMarkGone WaitReason = "mark_gone"
	// WaitStorage is a failed object listing or delete.
	WaitStorage WaitReason = "storage_error"
	// WaitUnknown is any other failure.
	WaitUnknown WaitReason = "unknown"
)

// WaitReasons lists every reason a backlog row can carry.
func WaitReasons() []WaitReason {
	return []WaitReason{WaitPending, WaitHeld, WaitOwnerDeleting, WaitRestore, WaitNoList, WaitMarkGone, WaitStorage, WaitUnknown}
}

// Verdict is the current state of the conversation behind an inferred purge.
type Verdict int

const (
	// VerdictUnknown must never erase.
	VerdictUnknown Verdict = iota
	// VerdictDeleted confirms the conversation's own deletion, or a finished account erase.
	VerdictDeleted
	// VerdictLive means the conversation exists and is not deleted.
	VerdictLive
	// VerdictOwnerDeleting means an account deletion hides the conversation's state.
	VerdictOwnerDeleting
)

// Eraser holds the outside authorities and effects of a cleanup.
type Eraser struct {
	// Begin takes the owner's erase gate unless a legal hold is active. It must fail when the hold
	// state cannot be read. No hold can be placed until release, or until the gate expires.
	Begin func(ctx context.Context, uid string) (held bool, release func(context.Context) error, err error)
	// Verify reads the conversation behind an inferred purge.
	Verify func(ctx context.Context, uid, conversation string) (Verdict, error)
	// Remove deletes staged objects. A blank chunk key is the owner's whole staging prefix. It stops
	// with ErrMore once SliceSpent(ctx) and objects are left.
	Remove func(ctx context.Context, uid, chunk string) error
	// Opened reports that an operator has opened a deletion behind hidden words, and fails when nobody can know. Show has
	// them shown. The command may have stopped after it had opened the deletion.
	Opened func(context.Context, HiddenWords) (bool, error)
	Show   func(context.Context, HiddenWords) error
	// Keep reports an owner whose words no timer may erase. An error keeps them too.
	Keep func(ctx context.Context, uid string) (bool, error)
	// Failed observes each failed row, after the row has been backed off.
	Failed func(error)
}

// ErrStorage marks a failed removal of staged objects.
var ErrStorage = errors.New("remove staged session objects")

// errHeld stops an erase for a legal hold. It is a wait, not a failure.
var errHeld = errors.New("legal hold")

// ErrMore reports work left when a slice's time was up. The next slice reads the hold again.
var ErrMore = errors.New("more session data to erase")

// A slice does up to sliceWork of erasing and must have committed by sliceLimit. The erase gate
// outlives it, so nothing it does can land after a later hold.
const (
	sliceWork  = 5 * time.Second
	sliceLimit = 10 * time.Second
)

// slice is one row's work under one erase gate.
type slice struct {
	Eraser

	cancel  context.CancelFunc
	release func(context.Context) error
	unknown bool
}

func (e Eraser) slice(ctx context.Context) (context.Context, *slice) {
	ctx, cancel := context.WithTimeout(ctx, sliceLimit)
	return ctx, &slice{Eraser: e, cancel: cancel}
}

// SliceSpent reports that a slice must start no new erase work. Outside a slice it is always true.
// Context deadlines run on the wall clock, so this reads the same one.
func SliceSpent(ctx context.Context) bool {
	deadline, ok := ctx.Deadline()
	return !ok || !clock.System{}.Now().Before(deadline.Add(sliceWork-sliceLimit))
}

// permit runs at the point of erasure. An unreadable hold refuses.
func (w *slice) permit(ctx context.Context, uid string) error {
	if w.Begin == nil {
		return errors.New("missing legal hold authority")
	}
	held, release, err := w.Begin(ctx, uid)
	if err != nil {
		return err
	}
	if held {
		return errHeld
	}
	w.release = release
	return nil
}

func (w *slice) remove(ctx context.Context, uid, chunk string) error {
	err := w.Remove(ctx, uid, chunk)
	if err == nil || errors.Is(err, ErrMore) {
		return err
	}
	w.unknown = true
	return errors.Join(ErrStorage, err)
}

// end releases the gate after the commit. A failed delete or commit may still land, so the gate is
// then left to expire. A failed release only delays a hold until the same expiry.
func (w *slice) end(ctx context.Context, err error) {
	w.cancel()
	if w.release == nil || w.unknown || err != nil {
		return
	}
	ctx, cancel := context.WithTimeout(context.WithoutCancel(ctx), 3*time.Second)
	defer cancel()
	if releaseErr := w.release(ctx); releaseErr != nil && w.Failed != nil {
		w.Failed(releaseErr)
	}
}

func waitReason(err error) WaitReason {
	switch {
	case errors.Is(err, errHeld):
		return WaitHeld
	case errors.Is(err, errOwnerDeleting), errors.Is(err, docstore.ErrOwnerDeleting):
		return WaitOwnerDeleting
	case errors.Is(err, errRestore):
		return WaitRestore
	case errors.Is(err, docstore.ErrNoTimedErasureList):
		return WaitNoList
	case errors.Is(err, docstore.ErrDeletionMarkGone):
		return WaitMarkGone
	case errors.Is(err, ErrMore), errors.Is(err, docstore.ErrEraseGateBusy):
		return WaitPending
	case errors.Is(err, ErrStorage):
		return WaitStorage
	}
	return WaitUnknown
}

var errOwnerDeleting = errors.New("account deletion is not final")

var errRestore = errors.New("live conversation waits for its restore")

// Expected reports a wait that is correct behaviour rather than a failure or a delay.
func (r WaitReason) Expected() bool {
	return r == WaitHeld || r == WaitOwnerDeleting || r == WaitRestore
}

// backoffSQL delays a waiting row. An expected wait lasts days, so check hourly. A failure waits a tenth of its age, between 30 seconds and 15 minutes.
func backoffSQL(since string) string {
	return `clock_timestamp()+CASE WHEN $1 IN ('held','owner_deleting','restore') THEN interval '1 hour'
		WHEN $1='pending' THEN interval '30 seconds'
		ELSE LEAST(GREATEST((clock_timestamp()-` + since + `)/10,interval '30 seconds'),interval '15 minutes') END`
}

// step is one kind of cleanup. It takes one due row, and reports whether it found one.
type step func(context.Context, Eraser) (bool, error)

func (s Store) steps() []step {
	return []step{s.purgeWithheldText, s.purgeDeleted, s.purgeHiddenWords, s.purgeRefusedStaging, s.purgeHiddenSound, s.purgeExternalStaging}
}

// Purge processes one due row of the first kind that has one.
func (s Store) Purge(ctx context.Context, e Eraser) (bool, error) {
	for _, next := range s.steps() {
		if worked, err := next(ctx, e); worked || err != nil {
			return worked, err
		}
	}
	return false, nil
}

// PurgeDue works through every kind of cleanup. A failed row is backed off and reported, and the
// rest carry on. Each kind has its own time limit so that none can keep the next from running.
func (s Store) PurgeDue(ctx context.Context, e Eraser) error {
	var failures error
	for _, next := range s.steps() {
		failures = errors.Join(failures, drain(ctx, e, next))
	}
	return failures
}

const stepBudget = 30 * time.Second

func drain(ctx context.Context, e Eraser, next step) (first error) {
	ctx, cancel := context.WithTimeout(ctx, stepBudget)
	defer cancel()
	for {
		worked, err := next(ctx, e)
		if err != nil {
			if e.Failed != nil {
				e.Failed(err)
			}
			if first == nil {
				first = err
			}
		}
		if !worked || ctx.Err() != nil {
			return first
		}
	}
}

// settle records why the row waits. The caller's transaction may be aborted by the failure, so it
// has already rolled back. Not saving the backoff ends this kind of cleanup for the pass.
func (s Store) settle(ctx context.Context, cause error, sql string, args ...any) (bool, error) {
	save, cancel := context.WithTimeout(context.WithoutCancel(ctx), 3*time.Second)
	defer cancel()
	_, err := s.pool.Exec(save, sql, append([]any{string(waitReason(cause))}, args...)...)
	if reason := waitReason(cause); reason != WaitStorage && reason != WaitUnknown {
		cause = nil
	}
	return err == nil, errors.Join(cause, err)
}
