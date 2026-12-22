package sessionstore

import (
	"context"
	"errors"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// VendorFailure is why a vendor send returned no transcript.
type VendorFailure string

const (
	// VendorRefused is a refusal that was certainly not billed.
	VendorRefused VendorFailure = "refused"
	// VendorUnresolved is any other failed send. It may have been billed.
	VendorUnresolved VendorFailure = "unresolved"
	// VendorNoWords is a billed reply without usable words.
	VendorNoWords VendorFailure = "no_words"
	// leaseExpired is a granted reservation whose worker never reported.
	leaseExpired VendorFailure = "lease_expired"
	// chunkRecovered is a chunk an older worker failed for good after a lost or failed send.
	chunkRecovered VendorFailure = "recovered"
)

// resent marks the second and last vendor send of a chunk routed to a vendor.
const resent = "COALESCE(c.metadata ? 'vendor_resend',false)"

// mayResend limits a chunk to two vendor sends, counted on its row so that a
// restart cannot forget one. A chunk the GPU handed over always starts on
// Modulate, so Soniox is its second.
const mayResend = `(c.route IN ('modulate','soniox') AND NOT ` + resent + `
		AND NOT (c.route='soniox' AND ` + handedOver + `))`

// Both vendors identify the language themselves and workerd requires both keys,
// so the other vendor can always take the chunk.
const otherVendor = "CASE c.route WHEN 'modulate' THEN 'soniox' ELSE 'modulate' END"

const gpuBackoff = "LEAST(600, 5 * (1 << LEAST(GREATEST(c.attempts-1,0),7))) * interval '1 second'"

const resendSQL = `UPDATE session_chunks c SET state='pending',route=` + otherVendor + `,attempts=0,reservation=NULL,reserved_at=NULL,
			lease_until=NULL,authorized_at=NULL,ready_at=statement_timestamp(),
			metadata=COALESCE(c.metadata,'{}'::jsonb)||jsonb_build_object('vendor_resend',$4::text)
		FROM sessions s
		WHERE c.authorized_at IS NOT NULL AND c.result IS NULL AND ` + mayResend + ` AND ` + liveComputeReservation + `
		  AND ` + visibleSession + ` AND ` + recordEligible + `
		RETURNING ` + handedOver

// FailVendor records a vendor send that produced no transcript. The first gives
// the chunk one more send, to the other vendor, even when the first may have been
// billed: a second bill costs less than lost audio. The second is terminal, as is
// any failure of a deleted or refused owner's chunk.
func (s *Store) FailVendor(ctx context.Context, a queue.Admitting, held Lease, cause VendorFailure) (resent bool, err error) {
	if err = a.Err(); err != nil {
		return false, err
	}
	paid := cause != VendorRefused
	key, token := held.Chunk.Key, held.Reservation()
	var handed bool
	err = s.pool.QueryRow(ctx, resendSQL, a.Tenant(), key, token, string(cause)).Scan(&handed)
	if err != nil && !errors.Is(err, pgx.ErrNoRows) {
		return false, err
	}
	if err == nil {
		if handed {
			s.observeHandoverTo("soniox")
		}
		s.observeInterruptedChunks(held.Chunk.Route, cause, true, 1)
		return true, nil
	}
	changed, err := s.Settle(ctx, a, key, token, session.Result{Paid: paid, Failed: true, FailureReason: string(cause)})
	if changed && err == nil {
		s.observeInterruptedChunks(held.Chunk.Route, cause, false, 1)
	}
	return false, err
}

// neverSent is a chunk that failed only because its allowance hold ran out. It
// starts fresh: its own route, every attempt and both vendor sends.
const neverSent = "(c.authorized_at IS NULL AND COALESCE(c.settled_at>=c.allowance_deadline,false))"

// nextRoute is where a chunk whose compute was lost goes next, or NULL when it has
// no try left. $1 is the GPU attempt cap and $2 whether vendors take a chunk that
// used it, as they do after a reported failure.
const nextRoute = `CASE WHEN ` + neverSent + ` THEN c.route
				WHEN c.authorized_at IS NULL THEN NULL
				WHEN c.route='gpu' AND c.attempts < $1 THEN 'gpu'
				WHEN c.route='gpu' AND $2 THEN 'modulate'
				WHEN ` + mayResend + ` THEN ` + otherVendor + ` END`

// sendAgain returns a chunk to pending on d.next, and retryMetadata counts a vendor
// chunk's send with its cause, $3.
const sendAgain = `state='pending',route=d.next,lease_until=NULL,reservation=NULL,reserved_at=NULL,authorized_at=NULL,
			attempts=CASE WHEN d.next='gpu' AND NOT ` + neverSent + ` THEN c.attempts ELSE 0 END,
			ready_at=statement_timestamp()+CASE WHEN d.next='gpu' AND NOT ` + neverSent + ` THEN ` + gpuBackoff + ` ELSE interval '0' END`

const retryMetadata = `CASE WHEN d.next='gpu' OR ` + neverSent + ` THEN COALESCE(c.metadata,'{}'::jsonb)
				WHEN d.route='gpu' THEN (COALESCE(c.metadata,'{}'::jsonb)-'vendor_spans')||jsonb_build_object('gpu_handover',
					jsonb_build_array(jsonb_build_object('start',0,'end',c.capture_end_s-c.capture_start_s)))
				ELSE COALESCE(c.metadata,'{}'::jsonb)||jsonb_build_object('vendor_resend',$3::text) END`

const expireAuthorizedSQL = `WITH due AS (
		SELECT c.uid,c.chunk_key,c.route,CASE WHEN ` + visibleSession + ` AND ` + recordEligible + ` THEN
			` + nextRoute + ` END AS next
		FROM session_chunks c JOIN sessions s USING(uid,session_id)
		WHERE c.state='reserved' AND c.authorized_at IS NOT NULL AND c.lease_until<=statement_timestamp() AND c.result IS NULL
		ORDER BY c.uid,c.chunk_key FOR UPDATE OF c SKIP LOCKED
	), failed AS (
		UPDATE session_chunks c SET state='failed',lease_until=NULL,settled_at=statement_timestamp(),paid=true,
			metadata=COALESCE(c.metadata,'{}'::jsonb)||jsonb_build_object('failure_reason',$3::text),
			retention_ambiguous=CASE WHEN c.kind='native_record' THEN true END
		FROM due d WHERE d.next IS NULL AND c.uid=d.uid AND c.chunk_key=d.chunk_key
		RETURNING d.route,d.next
	), retried AS (
		UPDATE session_chunks c SET ` + sendAgain + `,metadata=` + retryMetadata + `,
			retention_ambiguous=CASE WHEN c.kind='native_record' THEN true END
		FROM due d WHERE d.next IS NOT NULL AND c.uid=d.uid AND c.chunk_key=d.chunk_key
		RETURNING d.route,d.next
	) SELECT route,COALESCE(next,''),count(*) FROM (SELECT * FROM failed UNION ALL SELECT * FROM retried) e GROUP BY 1,2`

// ExpireAuthorized recovers reservations whose worker was lost after its grant,
// even if no compute workers are polling for their route. A GPU chunk retries
// while it has attempts left, then goes to the vendors. A vendor chunk gets its
// one resend. The rest settle as failed, once. None of this is metered.
func (s *Store) ExpireAuthorized(ctx context.Context, gpuAttempts int) error {
	rows, err := s.pool.Query(ctx, expireAuthorizedSQL, gpuAttempts, s.SecondTranscriber, string(leaseExpired))
	if err != nil {
		return err
	}
	type expired struct {
		Route, Next session.Route
		Count       int
	}
	groups, err := pgx.CollectRows(rows, pgx.RowToStructByPos[expired])
	if err != nil {
		return err
	}
	for _, group := range groups {
		s.observeInterruptedChunks(group.Route, leaseExpired, group.Next != "", group.Count)
		if group.Route == session.GPU && group.Next == session.Modulate {
			for range group.Count {
				s.observeHandoverTo("modulate")
			}
		}
	}
	for {
		recovered, err := s.ReplayVendorReceipt(ctx, "")
		if !recovered || err != nil {
			return err
		}
	}
}

func (s *Store) observeInterruptedChunks(route session.Route, cause VendorFailure, again bool, count int) {
	if s.observeInterrupted == nil {
		return
	}
	outcome := "failed"
	if again {
		outcome = "retried"
	}
	s.observeInterrupted(route, cause, outcome, count)
}
