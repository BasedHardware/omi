package sessionstore

import (
	"context"
	"errors"
	"time"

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
	// VendorJobPending is a Soniox job cut off by shutdown or its deadline. The
	// chunk can resume it without another paid send.
	VendorJobPending VendorFailure = "job_pending"
	// VendorNoWords is a billed reply without usable words.
	VendorNoWords VendorFailure = "no_words"
	// chunkRecovered is a chunk an older worker failed for good after a lost or failed send.
	chunkRecovered VendorFailure = "recovered"
	// leaseExpired is a granted reservation whose worker never reported.
	leaseExpired VendorFailure = "lease_expired"
)

// resent marks the second and last vendor send of a chunk routed to a vendor.
const resent = "COALESCE(c.metadata ? 'vendor_resend',false)"

// failedOnce is a chunk on its way to a vendor after a GPU or vendor failure. It
// waits for the owner's allowance and deletion fences again.
const failedOnce = "(" + handedOver + " OR " + resent + ")"

// resumable is a chunk whose paid Soniox job is saved and may still finish. Each
// resume uses an attempt.
const resumable = "(c.route='soniox' AND COALESCE(c.metadata ? 'vendor_job',false) AND c.attempts < 3)"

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
			metadata=(COALESCE(c.metadata,'{}'::jsonb)-'vendor_job')||jsonb_build_object('vendor_resend',$4::text)
		FROM sessions s
		WHERE c.authorized_at IS NOT NULL AND c.result IS NULL AND ` + mayResend + ` AND ` + liveComputeReservation + `
		  AND ` + visibleSession + ` AND ` + recordEligible + `
		RETURNING ` + handedOver

const resumeSQL = `UPDATE session_chunks c SET state='pending',reservation=NULL,reserved_at=NULL,
			lease_until=NULL,authorized_at=NULL,ready_at=statement_timestamp()
		FROM sessions s
		WHERE c.authorized_at IS NOT NULL AND c.result IS NULL AND ` + resumable + ` AND ` + liveComputeReservation + `
		  AND ` + visibleSession + ` AND ` + recordEligible

// WaitForVendor returns a chunk whose last send met a vendor that is down to pending on
// the same vendor, after a delay. It reports false when the chunk still has its other
// vendor. A refusal that was certainly not billed uses nothing. Any other send may have
// been, so those stop at the attempt cap.
func (s *Store) WaitForVendor(ctx context.Context, a queue.Admitting, held Lease, cause VendorFailure, after time.Duration) (bool, error) {
	if err := a.Err(); err != nil {
		return false, err
	}
	tag, err := s.pool.Exec(ctx, `UPDATE session_chunks c SET state='pending',reservation=NULL,reserved_at=NULL,
			lease_until=NULL,authorized_at=NULL,ready_at=statement_timestamp()+$5::bigint*interval '1 microsecond',
			attempts=c.attempts-CASE WHEN $4 THEN 1 ELSE 0 END,metadata=COALESCE(c.metadata,'{}'::jsonb)-'vendor_job'
		FROM sessions s
		WHERE c.authorized_at IS NOT NULL AND c.result IS NULL AND NOT `+mayResend+` AND ($4 OR c.attempts < $6)
		  AND `+liveComputeReservation+` AND `+visibleSession+` AND `+recordEligible,
		a.Tenant(), held.Chunk.Key, held.Reservation(), cause == VendorRefused, after.Microseconds(), DefaultMaxAttempts)
	waiting := err == nil && tag.RowsAffected() == 1
	if waiting {
		s.observeInterruptedChunks(held.Chunk.Route, cause, true, 1)
	}
	return waiting, err
}

// RecordVendorJob saves the Soniox job a granted chunk has paid for.
func (s *Store) RecordVendorJob(ctx context.Context, a queue.Admitting, key, token, job string) error {
	if err := a.Err(); err != nil {
		return err
	}
	tag, err := s.pool.Exec(ctx, `UPDATE session_chunks SET metadata=COALESCE(metadata,'{}'::jsonb)||jsonb_build_object('vendor_job',$4::text)
		WHERE uid=$1 AND chunk_key=$2 AND reservation=$3 AND state='reserved' AND route='soniox' AND authorized_at IS NOT NULL`,
		a.Tenant(), key, token, job)
	if err == nil && tag.RowsAffected() == 0 {
		return session.ErrLease
	}
	return err
}

// FailVendor records a vendor send that produced no transcript. The first gives
// the chunk one more send, to the other vendor, even when the first may have been
// billed: a second bill costs less than lost audio. The second is terminal, as is
// any failure of a deleted or refused owner's chunk. A pending job is not a failed
// send: its chunk resumes it first.
func (s *Store) FailVendor(ctx context.Context, a queue.Admitting, held Lease, cause VendorFailure) (resent bool, err error) {
	if err = a.Err(); err != nil {
		return false, err
	}
	paid := cause != VendorRefused
	key, token := held.Chunk.Key, held.Reservation()
	if cause == VendorJobPending {
		tag, resumeErr := s.pool.Exec(ctx, resumeSQL, a.Tenant(), key, token)
		if resumeErr != nil {
			return false, resumeErr
		}
		if tag.RowsAffected() == 1 {
			s.observeInterruptedChunks(held.Chunk.Route, cause, true, 1)
			return true, nil
		}
		cause = VendorUnresolved
	}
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

// nextRoute is where a chunk whose compute was lost goes next, or NULL when it has
// no try left. A GPU chunk out of attempts goes to the vendors, as a reported failure
// does. $1 is the GPU attempt cap and $2 whether vendors take such a chunk.
const nextRoute = `CASE WHEN c.route='gpu' AND c.attempts < $1 THEN 'gpu'
				WHEN c.route='gpu' AND $2 THEN 'modulate'
				WHEN ` + resumable + ` THEN 'soniox'
				WHEN ` + mayResend + ` THEN ` + otherVendor + ` END`

// retryMetadata is a chunk's metadata on its next route, d.next. Moving to the other
// vendor counts the send, with its cause.
func retryMetadata(cause VendorFailure) string {
	return `CASE WHEN d.next=d.route THEN COALESCE(c.metadata,'{}'::jsonb)
				WHEN d.route='gpu' THEN (COALESCE(c.metadata,'{}'::jsonb)-'vendor_spans')||jsonb_build_object('gpu_handover',
					jsonb_build_array(jsonb_build_object('start',0,'end',c.capture_end_s-c.capture_start_s)))
				ELSE (COALESCE(c.metadata,'{}'::jsonb)-'vendor_job')||jsonb_build_object('vendor_resend','` + string(cause) + `'::text) END`
}

func expireAuthorizedSQL() string {
	return `WITH due AS (
		SELECT c.uid,c.chunk_key,c.route,CASE WHEN ` + visibleSession + ` AND ` + recordEligible + ` THEN
			` + nextRoute + ` END AS next
		FROM session_chunks c JOIN sessions s USING(uid,session_id)
		WHERE c.state='reserved' AND c.authorized_at IS NOT NULL AND c.lease_until<=statement_timestamp() AND c.result IS NULL
		ORDER BY c.uid,c.chunk_key FOR UPDATE OF c SKIP LOCKED
	), failed AS (
		UPDATE session_chunks c SET state='failed',lease_until=NULL,settled_at=statement_timestamp(),paid=true,
			metadata=COALESCE(c.metadata,'{}'::jsonb)||'{"failure_reason":"lease_expired"}'::jsonb,
			retention_ambiguous=CASE WHEN c.kind='native_record' THEN true END
		FROM due d WHERE d.next IS NULL AND c.uid=d.uid AND c.chunk_key=d.chunk_key
		RETURNING d.route,d.next
	), retried AS (
		UPDATE session_chunks c SET state='pending',route=d.next,lease_until=NULL,reservation=NULL,reserved_at=NULL,authorized_at=NULL,
			attempts=CASE WHEN d.next=d.route THEN c.attempts ELSE 0 END,
			ready_at=statement_timestamp()+CASE WHEN d.next=d.route THEN ` + gpuBackoff + ` ELSE interval '0' END,
			metadata=` + retryMetadata(leaseExpired) + `,
			retention_ambiguous=CASE WHEN c.kind='native_record' THEN true END
		FROM due d WHERE d.next IS NOT NULL AND c.uid=d.uid AND c.chunk_key=d.chunk_key
		RETURNING d.route,d.next
	) SELECT route,COALESCE(next,''),count(*) FROM (SELECT * FROM failed UNION ALL SELECT * FROM retried) e GROUP BY 1,2`
}

// ExpireAuthorized recovers reservations whose worker was lost after its grant,
// even if no compute workers are polling for their route. A GPU chunk retries
// while it has attempts left, then goes to the vendors. A vendor chunk resumes its
// saved Soniox job, or else gets its one resend. The rest settle as failed, once. None of this is metered.
func (s *Store) ExpireAuthorized(ctx context.Context, gpuAttempts int) error {
	rows, err := s.pool.Query(ctx, expireAuthorizedSQL(), gpuAttempts, s.SecondTranscriber)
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
