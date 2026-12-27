package sessionstore

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// ErrServerTextOff reports an owner on the no-server-text list: no recogniser, ours or a
// vendor's, may get the sound. The chunk waits with its audio and its attempts.
var ErrServerTextOff = errors.New("session: server text is off for this owner")

const (
	// serverTextPause is how long a listed owner's chunk waits before it is asked again.
	serverTextPause = time.Hour
	// serverTextRetry follows a list that could not be read. It must not park other owners for long.
	serverTextRetry = 30 * time.Second
)

// CheckServerText runs before sound goes to a recogniser. A list that cannot be read is
// not a yes.
func (s *Store) CheckServerText(ctx context.Context, a queue.Admitting, recogniser string) error {
	if s.ReadServerTextOff == nil {
		return nil
	}
	ctx, cancel := context.WithTimeout(ctx, 350*time.Millisecond)
	defer cancel()
	off, err := s.ReadServerTextOff(ctx, a)
	outcome := "allow"
	switch {
	case err != nil:
		outcome = "unavailable"
	case off:
		outcome, err = "off", ErrServerTextOff
	}
	if s.ObserveServerText != nil {
		s.ObserveServerText(recogniser, outcome)
	}
	return err
}

// The chunks are locked by key first, as a deletion does (README, "Lock order").
const holdGPUSQL = `WITH held AS (SELECT c.chunk_key FROM session_chunks c JOIN unnest($2::text[],$3::text[]) AS h(chunk_key,reservation) USING(chunk_key,reservation)
		WHERE c.uid=$1 AND c.route='gpu' AND c.state='reserved' AND c.authorized_at IS NULL ORDER BY c.chunk_key FOR NO KEY UPDATE OF c)
	UPDATE session_chunks c SET state='pending',attempts=c.attempts-1,
		reservation=NULL,reserved_at=NULL,lease_until=NULL,
		ready_at=statement_timestamp()+$4::bigint*interval '1 microsecond'
		FROM held WHERE c.uid=$1 AND c.chunk_key=held.chunk_key`

// HoldGPU returns claimed chunks that were never granted, with the attempt the claim charged.
func (s *Store) HoldGPU(ctx context.Context, a queue.Admitting, leases []Lease, cause error) error {
	if err := a.Err(); err != nil {
		return err
	}
	pause := serverTextRetry
	if errors.Is(cause, ErrServerTextOff) {
		pause = serverTextPause
	}
	keys, reservations := make([]string, len(leases)), make([]string, len(leases))
	for i, l := range leases {
		keys[i], reservations[i] = string(l.Chunk.Key), l.Reservation()
	}
	_, err := s.pool.Exec(ctx, holdGPUSQL, a.Tenant(), keys, reservations, pause.Microseconds())
	return err
}
