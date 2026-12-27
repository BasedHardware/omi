package sessionstore

import (
	"cmp"
	"context"
	"encoding/json"
	"errors"
	"slices"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
	"github.com/BasedHardware/omi/backend-go/internal/session/rules"
)

// ErrDeletedTime reports sound from a time that its owner deleted, or whose time is not proven. It waits unchanged,
// with its audio and its attempts, until a person decides.
var ErrDeletedTime = errors.New("session: the owner deleted this time")

// DeletedTimePause is how long such a chunk waits before it is asked again.
const DeletedTimePause = serverTextPause

// DeletedTimeCopyAge is how old a waiting chunk's stored copy gets before it is written anew. The bucket deletes a copy by
// its age, and a person has three days to decide.
const DeletedTimeCopyAge = 24 * time.Hour

// firstGeneration is above every number that is not the time a bucket wrote a copy, in microseconds.
const firstGeneration = 1_000_000_000_000_000

// waitingCopiesSQL picks what no reader can see yet and no other rule is about to end: a chunk that waits for a recogniser,
// or whose words wait because another part of their session does.
const waitingCopiesSQL = `SELECT c.chunk_key,c.object_uri,c.object_generation
 FROM session_chunks c JOIN sessions s USING(uid,session_id)
 WHERE c.uid=$1 AND c.object_uri IS NOT NULL AND c.staging_purge_at IS NULL AND c.object_generation>1000000000000000
 AND to_timestamp(c.object_generation/1000000.0)<statement_timestamp()-$2::bigint*interval '1 microsecond'
 AND (c.state='pending' AND NOT ` + parkedChunk + `
 OR c.state='failed' AND c.metadata ? 'second_error_due'
 OR c.state='complete' AND (COALESCE(c.result_revision,0)=0 OR c.result_revision>s.flushed))
 AND ` + visibleSession + ` AND (c.object_generation,c.chunk_key)>($3,$4) ORDER BY c.object_generation,c.chunk_key LIMIT 200`

// WaitingCopies returns the owner's unpublished chunks whose stored copy is older than DeletedTimeCopyAge, oldest first after the previous page.
func (s *Store) WaitingCopies(ctx context.Context, a queue.Admitting, after session.Chunk) ([]session.Chunk, error) {
	rows, err := s.pool.Query(ctx, waitingCopiesSQL, a.Tenant(), DeletedTimeCopyAge.Microseconds(), after.Object.Generation, after.Key)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, func(row pgx.CollectableRow) (c session.Chunk, err error) {
		err = row.Scan(&c.Key, &c.Object.URI, &c.Object.Generation)
		return c, err
	})
}

// deletedTimeBinding trusts the time of what the server recorded live, and of a phone's file that came in after the
// upload door knew the deleted time: only the phone app marks a time that it guessed, and only the door sees its version.
func deletedTimeBinding(c session.Chunk) docstore.DeletionBinding {
	var meta session.Metadata
	unread := len(c.Metadata) > 0 && json.Unmarshal(c.Metadata, &meta) != nil
	binding := docstore.DeletionBinding{Key: string(c.Key), Device: meta.ClientDeviceID, Start: c.CaptureStart, End: c.CaptureEnd,
		Untrusted: unread || meta.UntrustedCapture}
	binding.Unproven, binding.Arrived = sentBy(c, meta.ClientPlatform, meta.ClientDeviceID, meta.HoldAcceptedAt)
	binding.Stored = storedAt(c.Object.Generation)
	return binding
}

func storedAt(generation int64) time.Time {
	if generation > firstGeneration {
		return time.UnixMicro(generation)
	}
	return time.Time{}
}

// sentBy says whether a chunk's sender proves nothing, and when an upload came in. Sound that a hold kept first came in
// before this store got it.
func sentBy(c session.Chunk, client, device string, held *time.Time) (unproven bool, arrived time.Time) {
	if c.Kind == session.NativeRecord {
		return false, time.Time{}
	}
	platform, _, _ := strings.Cut(cmp.Or(client, device), "_")
	arrived = c.ReceivedAt
	if held != nil && held.Before(arrived) {
		arrived = *held
	}
	return arrived.IsZero() || platform != "ios" && platform != "android", arrived
}

// DeletedTimes knows what owners deleted. Both answers come from memory.
type DeletedTimes interface {
	// DeletedTimeApplies says whether this owner has a deleted time. Only then are chunks worth loading.
	DeletedTimeApplies(context.Context, docstore.Live) (bool, error)
	// DeletedTimeWaits says of each chunk whether it waits, and returns nothing for an owner without a deleted time.
	DeletedTimeWaits(context.Context, docstore.Live, []docstore.DeletionBinding) ([]bool, error)
	// DeletedTimeOwners names the owners with a deleted time.
	DeletedTimeOwners() []string
}

func (s *Store) deletedTimeApplies(ctx context.Context, a queue.Admitting) (bool, error) {
	if s.DeletedTimes == nil {
		return false, nil
	}
	return s.DeletedTimes.DeletedTimeApplies(ctx, a)
}

func (s *Store) deletedTimeWaits(ctx context.Context, a queue.Admitting, chunks ...session.Chunk) ([]bool, error) {
	if s.DeletedTimes == nil {
		return nil, nil
	}
	bindings := make([]docstore.DeletionBinding, len(chunks))
	for i, c := range chunks {
		bindings[i] = deletedTimeBinding(c)
	}
	return s.DeletedTimes.DeletedTimeWaits(ctx, a, bindings)
}

// CheckDeletedTime runs for one chunk before a recogniser gets it, and again before its result is taken.
func (s *Store) CheckDeletedTime(ctx context.Context, a queue.Admitting, key session.IdempotencyKey) error {
	if applies, err := s.deletedTimeApplies(ctx, a); err != nil || !applies {
		return err
	}
	chunk, err := s.Lookup(ctx, a, key)
	if err != nil {
		return err
	}
	waits, err := s.deletedTimeWaits(ctx, a, chunk)
	if err == nil && slices.Contains(waits, true) {
		return ErrDeletedTime
	}
	return err
}

// SplitDeletedTime divides claimed chunks of one owner into those that may go on and those that wait.
func (s *Store) SplitDeletedTime(ctx context.Context, a queue.Admitting, leases []Lease) (going, waiting []Lease, err error) {
	chunks := make([]session.Chunk, len(leases))
	for i, l := range leases {
		chunks[i] = l.Chunk
	}
	waits, err := s.deletedTimeWaits(ctx, a, chunks...)
	if err != nil || waits == nil {
		return leases, nil, err
	}
	for i, l := range leases {
		if waits[i] {
			waiting = append(waiting, l)
		} else {
			going = append(going, l)
		}
	}
	return going, waiting, nil
}

// unheld is publishable for a session that may reach its card. One result that waits holds up the whole session: a card is
// never written with a gap, and what readers can see already stays as it is.
func (s *Store) unheld(ctx context.Context, a queue.Admitting, tx pgx.Tx, row *session.Session) ([]rules.Captured[session.Chunk], []string, error) {
	results, handles, err := publishable(ctx, tx, row)
	if err != nil {
		return nil, nil, err
	}
	var chunks []session.Chunk
	for _, c := range results {
		if c.Value.ResultRevision == 0 || c.Value.ResultRevision > row.Flushed {
			chunks = append(chunks, c.Value)
		}
	}
	waits, err := s.deletedTimeWaits(ctx, a, chunks...)
	if err == nil && slices.Contains(waits, true) {
		err = ErrDeletedTime
	}
	return results, handles, err
}

// initializeUnheld gives a session its card. A recording of which every part waits gets none.
func (s *Store) initializeUnheld(ctx context.Context, a queue.Admitting, row session.Session, attempted bool, writer session.ConversationWriter) error {
	applies, err := s.deletedTimeApplies(ctx, a)
	if err != nil {
		return err
	}
	if applies {
		chunks, err := s.liveChunks(ctx, a, row.ID)
		if err != nil {
			return err
		}
		waits, err := s.deletedTimeWaits(ctx, a, chunks...)
		if err != nil {
			return err
		}
		if len(waits) > 0 && !slices.Contains(waits, false) {
			return ErrDeletedTime
		}
	}
	return s.initialize(ctx, a, row, attempted, writer)
}

// liveChunks reads what the rule asks about each chunk of a session that is not over.
func (s *Store) liveChunks(ctx context.Context, a queue.Admitting, id string) ([]session.Chunk, error) {
	rows, err := s.pool.Query(ctx, `SELECT chunk_key,capture_start_s,capture_end_s,received_at,kind,metadata,COALESCE(object_generation,0) FROM session_chunks
		WHERE uid=$1 AND session_id=$2 AND state IN ('pending','reserved','complete')`, a.Tenant(), id)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	var chunks []session.Chunk
	for rows.Next() {
		var c session.Chunk
		if err = rows.Scan(&c.Key, &c.CaptureStart, &c.CaptureEnd, &c.ReceivedAt, &c.Kind, &c.Metadata, &c.Object.Generation); err != nil {
			return nil, err
		}
		chunks = append(chunks, c)
	}
	return chunks, rows.Err()
}
