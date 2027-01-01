package session

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// Clock provides the current time to the session family.
type Clock interface {
	Now() time.Time
}

// Store persists and retrieves session chunks for intake.
type Store interface {
	// Admit returns the immutable identity of the first committed receipt.
	Admit(context.Context, queue.Admitting, Chunk) (Chunk, bool, error)
	Lookup(context.Context, queue.Admitting, IdempotencyKey) (Chunk, error)
	// Settle changes a reserved chunk once. A replay of the same reservation
	// returns changed=false after a successful commit.
	Settle(context.Context, queue.Admitting, IdempotencyKey, string, Result) (changed bool, err error)
}

// ConversationWriter runs under the owner scope. Initialize either creates a
// new processing row or binds a witnessed live conversation. Flush must
// condition its single write on the conversation still existing.
type ConversationWriter interface {
	Initialize(context.Context, queue.Admitting, Session) (Conversation, error)
	Flush(context.Context, queue.Admitting, Session, []Chunk) error
}

// ObjectStore stages and deletes audio for intake.
type ObjectStore interface {
	// Stage creates the chunk's copy, or returns the one already there.
	Stage(context.Context, queue.Admitting, IdempotencyKey, []byte) (ObjectRef, error)
	// Restage replaces the copy that an ended attempt left, unless it is under a hold. It
	// returns the copy that is there then, and whether that one is under a hold.
	Restage(ctx context.Context, a queue.Admitting, key IdempotencyKey, ended ObjectRef, audio []byte) (ref ObjectRef, held bool, err error)
	Open(context.Context, queue.Admitting, IdempotencyKey, ObjectRef) ([]byte, error)
	Delete(context.Context, queue.Admitting, IdempotencyKey, ObjectRef) error
}

// SummaryDisposition describes custody of a published session's summary.
// The zero value leaves the obligation pending.
type SummaryDisposition uint8

// Summary outcomes returned by the outbox.
const (
	SummaryDeferred SummaryDisposition = iota
	SummaryUnconfigured
	SummaryAccepted
	SummaryAlreadyAccepted
	SummaryParked
)

// Terminal permits handback only on confirmed acceptance or an explicit outbox stop.
func (d SummaryDisposition) Terminal() bool {
	switch d {
	case SummaryAccepted, SummaryAlreadyAccepted, SummaryParked:
		return true
	case SummaryDeferred, SummaryUnconfigured:
		return false
	}
	return false
}

// SummaryOutbox must confirm dispatch on active retries. A staged row alone is insufficient.
type SummaryOutbox interface {
	EnqueueSession(context.Context, queue.Admitting, Session, time.Time) (SummaryDisposition, error)
}
