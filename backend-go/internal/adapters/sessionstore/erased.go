package sessionstore

import (
	"context"
	"errors"
	"strconv"

	"github.com/jackc/pgx/v5"
	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// erasedReply is what refuseErased closed.
type erasedReply struct {
	closed   bool
	charged  string // the month whose claim reserved the chunk's seconds, empty when none did
	route    session.Route
	audio    settledAudio
	inferred bool // nobody confirmed the deletion yet
}

// inferredDeletion is true while a recording counts as deleted only because a publication did not find its card. A notice,
// or the cleanup's own check of the card, confirms the deletion.
const inferredDeletion = `EXISTS(SELECT FROM session_privacy_purges p WHERE p.uid=s.uid
 AND p.conversation_id IN (s.session_id,s.conversation_id,NULLIF(s.target_conversation_id,'')) AND p.inferred AND p.fenced_at IS NULL AND p.finished_at IS NULL)
 AND NOT EXISTS(SELECT FROM session_privacy_purges p WHERE p.uid=s.uid
 AND p.conversation_id IN ('',s.session_id,s.conversation_id,NULLIF(s.target_conversation_id,'')) AND (NOT p.inferred OR p.fenced_at IS NOT NULL))`

// RegisterInferredDeletions exports the count of answers and sends refused for a deletion that nobody confirmed. Each one
// is a recording that a person may still have. A paid one brought a reply that is gone.
func (s *Store) RegisterInferredDeletions(reg prometheus.Registerer) error {
	refused := prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_session_inferred_deletion_refusals_total",
		Help: "Chunks closed without their text because the recording counts as deleted, while only a missing card says so.",
	}, []string{"route", "paid"})
	for _, route := range []session.Route{session.GPU, session.Modulate, session.Soniox} {
		for _, paid := range []string{"true", "false"} {
			refused.WithLabelValues(string(route), paid) // An alert compares with an earlier value, so each series starts at 0.
		}
	}
	if err := reg.Register(refused); err != nil {
		return err
	}
	s.observeInferred = func(route session.Route, paid bool) {
		refused.WithLabelValues(string(route), strconv.FormatBool(paid)).Inc()
	}
	return nil
}

func (s *Store) refusedInferred(inferred bool, route session.Route, paid bool) {
	if inferred && s.observeInferred != nil {
		s.observeInferred(route, paid)
	}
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
			COALESCE(route,''),capture_end_s-capture_start_s,`+finalTry+`,EXISTS(SELECT FROM sessions s WHERE s.uid=c.uid AND s.session_id=c.session_id AND `+inferredDeletion+`)`, uid, key, token, paid).
		Scan(&gone.closed, &gone.charged, &gone.route, &gone.audio.route, &gone.audio.seconds, &gone.audio.extra, &gone.inferred)
	if errors.Is(err, pgx.ErrNoRows) {
		return gone, nil // This answer has no open grant, which the caller finds out.
	}
	return gone, err
}

// afterErased counts the paid call as a failure, so the counters hold no transcript that nobody keeps.
func (s *Store) afterErased(gone erasedReply, paid bool) {
	s.afterSettle(gone.route, session.Result{Paid: paid, Failed: true}, gone.audio)
	s.refusedInferred(gone.inferred, gone.audio.route, paid)
}
