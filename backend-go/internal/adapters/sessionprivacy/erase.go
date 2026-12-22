package sessionprivacy

import (
	"context"
	"errors"
	"time"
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
	// WaitStorage is a failed object listing or delete.
	WaitStorage WaitReason = "storage_error"
	// WaitUnknown is any other failure.
	WaitUnknown WaitReason = "unknown"
)

// WaitReasons lists every reason a backlog row can carry.
func WaitReasons() []WaitReason {
	return []WaitReason{WaitPending, WaitHeld, WaitOwnerDeleting, WaitRestore, WaitStorage, WaitUnknown}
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
	// Held reads the owner's legal hold. It must fail when the hold state cannot be read.
	Held func(ctx context.Context, uid string) (bool, error)
	// Verify reads the conversation behind an inferred purge.
	Verify func(ctx context.Context, uid, conversation string) (Verdict, error)
	// Remove deletes staged objects. A blank chunk key is the owner's whole staging prefix.
	Remove func(ctx context.Context, uid, chunk string) error
	// Failed observes each failed row, after the row has been backed off.
	Failed func(error)
}

// ErrStorage marks a failed removal of staged objects.
var ErrStorage = errors.New("remove staged session objects")

// errHeld stops an erase for a legal hold. It is a wait, not a failure.
var errHeld = errors.New("legal hold")

// permit runs at the point of erasure. An unreadable hold refuses.
func (e Eraser) permit(ctx context.Context, uid string) error {
	if e.Held == nil {
		return errors.New("missing legal hold authority")
	}
	held, err := e.Held(ctx, uid)
	if err != nil {
		return err
	}
	if held {
		return errHeld
	}
	return nil
}

func (e Eraser) remove(ctx context.Context, uid, chunk string) error {
	if err := e.Remove(ctx, uid, chunk); err != nil {
		return errors.Join(ErrStorage, err)
	}
	return nil
}

func waitReason(err error) WaitReason {
	switch {
	case errors.Is(err, errHeld):
		return WaitHeld
	case errors.Is(err, errOwnerDeleting):
		return WaitOwnerDeleting
	case errors.Is(err, errRestore):
		return WaitRestore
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
		ELSE LEAST(GREATEST((clock_timestamp()-` + since + `)/10,interval '30 seconds'),interval '15 minutes') END`
}

// step is one kind of cleanup. It takes one due row, and reports whether it found one.
type step func(context.Context, Eraser) (bool, error)

func (s Store) steps() []step {
	return []step{s.purgeWithheldText, s.purgeDeleted, s.purgeRefusedStaging, s.purgeExternalStaging}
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
	if waitReason(cause).Expected() {
		cause = nil
	}
	return err == nil, errors.Join(cause, err)
}
