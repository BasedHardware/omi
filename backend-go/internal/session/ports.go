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
	Stage(context.Context, queue.Admitting, IdempotencyKey, []byte) (ObjectRef, error)
	Open(context.Context, queue.Admitting, IdempotencyKey, ObjectRef) ([]byte, error)
	Delete(context.Context, queue.Admitting, IdempotencyKey, ObjectRef) error
}
