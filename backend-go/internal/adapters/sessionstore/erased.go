package sessionstore

import (
	"context"
	"errors"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// erasedReply is what refuseErased closed.
type erasedReply struct {
	closed  bool
	charged string // the month whose claim reserved the chunk's seconds, empty when none did
	route   session.Route
	audio   settledAudio
}

// refuseErased locks the session of an answer. When its recording is deleted, it ends the chunk as RefuseVendor does: the
// paid mark stays, while the text, a saved reply, the vendor's job and the reservation go. Nothing is metered or published.
func refuseErased(ctx context.Context, tx pgx.Tx, uid string, key session.IdempotencyKey, token string, paid bool) (gone erasedReply, err error) {
	deleted, err := lockSettling(ctx, tx, uid, key, token)
	if err != nil || !deleted {
		return gone, err
	}
	err = tx.QueryRow(ctx, `UPDATE session_chunks c SET state='failed',result=NULL,speech_seconds=0,paid=paid OR $4,
			metadata=metadata-'vendor_job',lease_until=NULL,reservation=NULL,reserved_at=NULL,authorized_at=NULL,settled_at=clock_timestamp()
		WHERE uid=$1 AND chunk_key=$2 AND reservation=$3 AND state='reserved' AND authorized_at IS NOT NULL
		RETURNING true,COALESCE(metadata->>'free_period',''),CASE WHEN COALESCE(metadata ? 'gpu_handover',false) THEN 'gpu' ELSE COALESCE(route,'') END,
			COALESCE(route,''),capture_end_s-capture_start_s,`+finalTry, uid, key, token, paid).
		Scan(&gone.closed, &gone.charged, &gone.route, &gone.audio.route, &gone.audio.seconds, &gone.audio.extra)
	if errors.Is(err, pgx.ErrNoRows) {
		return gone, nil // This answer has no open grant, which the caller finds out.
	}
	return gone, err
}

// afterErased counts the paid call as a failure, so the counters hold no transcript that nobody keeps.
func (s *Store) afterErased(gone erasedReply, paid bool) {
	s.afterSettle(gone.route, session.Result{Paid: paid, Failed: true}, gone.audio)
}
