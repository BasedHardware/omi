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

// deletedTimeBinding trusts the time of what the server recorded live, and of a phone's file that came in after the
// upload door knew the deleted time: only the phone app marks a time that it guessed, and only the door sees its version.
func deletedTimeBinding(c session.Chunk) docstore.DeletionBinding {
	var meta session.Metadata
	unread := len(c.Metadata) > 0 && json.Unmarshal(c.Metadata, &meta) != nil
	binding := docstore.DeletionBinding{Key: string(c.Key), Device: meta.ClientDeviceID, Start: c.CaptureStart, End: c.CaptureEnd,
		Untrusted: unread || meta.UntrustedCapture}
	binding.Unproven, binding.Arrived = sentBy(c, meta)
	return binding
}

// sentBy says whether a chunk's sender proves nothing, and when an upload came in. Sound that a hold kept first came in
// before this store got it.
func sentBy(c session.Chunk, meta session.Metadata) (unproven bool, arrived time.Time) {
	if c.Kind == session.NativeRecord {
		return false, time.Time{}
	}
	platform, _, _ := strings.Cut(cmp.Or(meta.ClientPlatform, meta.ClientDeviceID), "_")
	arrived = c.ReceivedAt
	if held := meta.HoldAcceptedAt; held != nil && held.Before(arrived) {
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
	rows, err := s.pool.Query(ctx, `SELECT chunk_key,capture_start_s,capture_end_s,received_at,kind,metadata FROM session_chunks
		WHERE uid=$1 AND session_id=$2 AND state IN ('pending','reserved','complete')`, a.Tenant(), id)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	var chunks []session.Chunk
	for rows.Next() {
		var c session.Chunk
		if err = rows.Scan(&c.Key, &c.CaptureStart, &c.CaptureEnd, &c.ReceivedAt, &c.Kind, &c.Metadata); err != nil {
			return nil, err
		}
		chunks = append(chunks, c)
	}
	return chunks, rows.Err()
}
