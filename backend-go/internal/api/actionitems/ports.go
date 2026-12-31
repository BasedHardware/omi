package actionitems

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Refusals a port reports with errors.Is. Each has one response. Any other error passes
// through to the shell unchanged: it answers a write that the deletion fence refused
// (docstore.ErrOwnerDeleting) and an erased account (apix.ErrAccountErased) itself, and
// everything else with 500.
var (
	// ErrMarkersUnavailable means the owner source check could not be completed.
	ErrMarkersUnavailable = errors.New("action items: source check unavailable")
	// ErrSourceUnavailable means a new task cites a conversation that is missing, deleted
	// or still recording.
	ErrSourceUnavailable = errors.New("action items: task source conversation is unavailable")
	// ErrContention means the write kept colliding with other writers and gave up.
	ErrContention = errors.New("action items: transaction contention exhausted")
	// ErrSharerDeleting means the owner's deletion fence has invalidated the share.
	ErrSharerDeleting = errors.New("action items: sharer is being deleted")
	// ErrGrantReadUnavailable means the store cannot read a sharer's tasks for a recipient.
	ErrGrantReadUnavailable = errors.New("action items: share-grant read is not available")
	// ErrShareUnavailable means an acceptance could not be recorded or checked.
	ErrShareUnavailable = errors.New("action items: share acceptance is unavailable")
	// ErrLinksUnavailable means goal and workstream links cannot be validated.
	ErrLinksUnavailable = errors.New("action items: task links cannot be validated")
)

// LinkConflictError is a goal or workstream link the task may not have. Message is the reason a
// client is shown: "goal does not exist", "workstream does not exist" or "task goal_id must
// match workstream goal_id".
type LinkConflictError struct{ Message string }

func (c *LinkConflictError) Error() string { return "action items: task link conflict" }

// Budget bounds one list request's reads: an instant after which no further page is
// started, and a document allowance charged with every document a scan returns. A zero
// Deadline or a MaxDocuments of zero or less leaves that dimension unbounded.
type Budget struct {
	Deadline     time.Time
	MaxDocuments int
}

// ListQuery is one list request as the store sees it. Limit is the number of rows to
// return after the offset; the route passes its page size plus one. A Limit of zero means
// as many as the hard cap allows.
type ListQuery struct {
	CheckSources   bool
	ConversationID *string
	Completed      *bool
	Start, End     *time.Time
	DueStart       *time.Time
	DueEnd         *time.Time
	Limit, Offset  int
	Budget         Budget
}

// ListResult is the ranked, windowed rows of a list read. Rows are normalized.
type ListResult struct {
	Rows      []rules.Row
	Truncated bool
	// Documents is how many documents the read was billed for.
	Documents int
}

// ConversationState is what the unit needs to know about a conversation before it shows
// or deletes that conversation's tasks.
type ConversationState struct {
	// Visible is false when the conversation is missing, soft-deleted or still recording.
	Visible bool
	// Locked is true when the conversation needs a paid plan.
	Locked bool
}

// CreateOrder is one create request as the store sees it: how to build each document once
// the transaction knows the account generation, and which conversations the new tasks cite.
type CreateOrder struct {
	Mutation rules.Mutation
	// Count is how many documents Build returns.
	Count int
	// Build returns the documents to write, in order. It is pure and may run more than once.
	Build func(stamp rules.Stamp) []rules.Fields
	// IdempotencyKey, when set, makes a single create return the existing row that carries
	// the same key instead of writing a second one.
	IdempotencyKey string
	// Sources are the conversations the new tasks cite; each must be visible.
	Sources []string
	// Now is the request's one clock reading.
	Now time.Time
}

// Created is the outcome of a create.
type Created struct {
	// Rows are the rows as stored, in request order.
	Rows []rules.Row
	// Reused is true when an idempotency key matched an existing row and nothing was written.
	Reused bool
}

// Decide is a pure decision about one row, made inside the write's transaction. found and
// current describe the row as stored. It returns what to write, or an error that refuses
// the whole request; the error reaches the handler unchanged. It may run more than once.
type Decide func(id string, found bool, current rules.Fields) (rules.Write, error)

// Screen is a pure decision about a set of rows that are about to be deleted, made inside
// the delete's transaction. A nil entry is a row that does not exist. An error refuses the
// whole request and reaches the handler unchanged.
type Screen func(rows []rules.Fields) error

// DeleteChunk is the most rows one delete transaction removes; Firestore allows 500 writes.
const DeleteChunk = 499

// PageKey addresses one cacheable list page: the unfiltered listing.
type PageKey struct {
	Limit, Offset int
	Completed     *bool
}

// Share is a stored task share: who shared which of their tasks.
type Share struct {
	UID         string
	DisplayName string
	TaskIDs     []string
}

// Reader reads the caller's action items. Every method runs behind the deletion fence.
type Reader interface {
	// Get optionally checks the source marker in the same snapshot as the task.
	Get(ctx context.Context, call apix.Call, id string, checkSource bool) (rules.Fields, bool, error)
	// GetMany returns the rows for ids in order; a nil entry is a row that does not exist.
	GetMany(ctx context.Context, call apix.Call, ids []string) ([]rules.Fields, error)
	List(ctx context.Context, call apix.Call, q ListQuery) (ListResult, error)
	// IDs returns every id (completed nil), or the non-deleted ids of one bucket.
	IDs(ctx context.Context, call apix.Call, completed *bool, budget Budget) (ids []string, truncated bool, err error)
	// PendingSync returns the rows awaiting export and the rows already exported.
	PendingSync(ctx context.Context, call apix.Call) (pending, synced []rules.Row, err error)
	Count(ctx context.Context, call apix.Call, conversationID string) (rules.Counts, error)
}

// Conversations reads what the conversation routes need about a conversation.
type Conversations interface {
	Conversation(ctx context.Context, call apix.Call, id string) (ConversationState, error)
	// Visible checks the source markers of a projected page, including cache hits.
	Visible(context.Context, apix.Call, []rules.Row) ([]rules.Row, error)
}

// MutationOptions carries the request's effect inputs alongside the row decisions.
type MutationOptions struct {
	CompletionMarker *time.Time
	VectorIDs        []string
}

// Writer changes the caller's action items. Every method commits in transactions that read
// the owner's deletion marker first, records the write's effects job before the commit and
// keeps the list caches coherent.
type Writer interface {
	Create(ctx context.Context, call apix.Call, order CreateOrder) (Created, error)
	// Sync applies each eligible entry independently, returning access in request order.
	Sync(ctx context.Context, call apix.Call, entries []rules.SyncEntry, now time.Time) ([]rules.Access, error)
	// Mutate applies one decision per id in one transaction: all writes commit or none.
	Mutate(ctx context.Context, call apix.Call, mutation rules.Mutation, ids []string, options MutationOptions, decide Decide) ([]rules.Write, error)
	// Delete removes rows in transactions of at most 499, each screened atomically.
	Delete(ctx context.Context, call apix.Call, mutation rules.Mutation, ids []string, screen Screen) error
}

// PageCache is the list page cache. It never fails a request: a miss is the fallback.
type PageCache interface {
	// ListVersion is the owner's cache version; ok is false when it cannot be read.
	ListVersion(ctx context.Context, call apix.Call) (version int64, ok bool)
	LoadPage(ctx context.Context, call apix.Call, version int64, key PageKey) (etag string, body []byte, ok bool)
	// StorePage stores a page only if pinned is still the current version.
	StorePage(ctx context.Context, call apix.Call, pinned int64, key PageKey, etag string, body []byte)
}

// Shares stores task shares and their acceptances.
type Shares interface {
	PutShare(ctx context.Context, call apix.Call, displayName string, taskIDs []string) (token string, err error)
	GetShare(ctx context.Context, call apix.Call, token string) (share Share, found bool)
	// AcceptShare marks the caller's acceptance; first is true only the first time.
	AcceptShare(ctx context.Context, call apix.Call, token string) (first bool, err error)
	UndoAcceptShare(ctx context.Context, call apix.Call, token string) error
	// ReadGranted reads the sharer's tasks on the authority of the share; a nil entry is a
	// task that does not exist, or whose source conversation was deleted.
	ReadGranted(ctx context.Context, call apix.Call, token string, share Share) ([]rules.Fields, error)
}

// Search finds the ids of the caller's tasks nearest to a query. It returns no ids, and no
// error, when the index cannot answer: search degrades to an empty result.
type Search interface {
	Search(ctx context.Context, call apix.Call, query string, limit int) ([]string, error)
}

// Directory resolves the caller's display name for a share.
type Directory interface {
	DisplayName(ctx context.Context, call apix.Call) (string, error)
}

// Throttle is the second, tighter list ceiling for the stale hot-loop client build.
type Throttle interface {
	// HotClient charges one request. When it refuses, retryAfter is the seconds to wait and
	// limit the ceiling. It allows when it cannot decide.
	HotClient(ctx context.Context, call apix.Call) (allowed bool, retryAfter, limit int)
}

// Links validates a task's goal and workstream. It returns a *LinkConflictError when the task
// may not carry them and ErrLinksUnavailable when it cannot decide.
type Links interface {
	Check(ctx context.Context, call apix.Call, goalID, workstreamID *string) error
}

// Ports is everything the unit needs from the outside.
type Ports struct {
	Reader        Reader
	Conversations Conversations
	Writer        Writer
	Cache         PageCache
	Shares        Shares
	Search        Search
	Directory     Directory
	Throttle      Throttle
	Links         Links
}
