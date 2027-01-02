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
	// VendorJobPending is a Soniox job cut off by shutdown or its deadline. The
	// chunk can resume it without another paid send.
	VendorJobPending VendorFailure = "job_pending"
	// VendorEmpty proves the first provider reported enough decoded audio.
	// A legacy "empty_reply" does not carry that proof.
	VendorEmpty VendorFailure = "empty_full_audio"
	// VendorNoWords is a billed reply without usable words.
	VendorNoWords VendorFailure = "no_words"
	// leaseExpired is a granted reservation whose worker never reported.
	leaseExpired VendorFailure = "lease_expired"
)

// resent marks the second ordinary vendor send of a chunk routed to a vendor.
const resent = "COALESCE(c.metadata ? 'vendor_resend',false)"

// failedOnce is a chunk on its way to a vendor after a GPU or vendor failure. It
// waits for the owner's allowance and deletion fences again.
const failedOnce = "(" + handedOver + " OR " + resent + ")"

// resumable is a chunk whose paid Soniox job is saved and may still finish. Each
// resume uses an attempt.
const resumable = "(NOT " + finalTry + " AND c.route='soniox' AND COALESCE(c.metadata ? 'vendor_job',false) AND c.attempts < 3)"

// mayResend limits a chunk to two ordinary vendor sends, counted on its row so that a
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
// billed. The second settles failed immediately. Only a pair of transient
// errors sets a due time. Ordinary sends resume a pending paid job first.
func (s *Store) FailVendor(ctx context.Context, a queue.Admitting, held Lease, cause VendorFailure, vendorError bool) (resent bool, err error) {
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
	reason := string(cause)
	if cause == VendorEmpty {
		cause = VendorNoWords // Keep existing cost and interruption categories.
	}
	if vendorError && s.SecondError && cause != VendorNoWords {
		reason = "error"
	}
	var handed bool
	err = s.pool.QueryRow(ctx, resendSQL, a.Tenant(), key, token, reason).Scan(&handed)
	if err != nil && !errors.Is(err, pgx.ErrNoRows) {
		return false, err
	}
	if err == nil {
		if handed {
			s.observeHandoverTo("soniox")
		}
		s.observeVendorFailure(held.Chunk, cause, true)
		s.observeResent(settledAudio{held.Chunk.Route, held.Chunk.CaptureEnd - held.Chunk.CaptureStart, false}, paid)
		return true, nil
	}
	changed, err := s.Settle(ctx, a, key, token, session.Result{Paid: paid, Failed: true, FailureReason: string(cause), VendorError: vendorError && cause != VendorNoWords})
	if changed && err == nil {
		s.observeVendorFailure(held.Chunk, cause, false)
	}
	return false, err
}

// A GPU chunk out of attempts goes to the vendors, as a reported failure does.
const expireAuthorizedSQL = `WITH due AS (
		SELECT c.uid,c.chunk_key,c.route,CASE WHEN ` + visibleSession + ` AND ` + recordEligible + ` THEN
			CASE WHEN c.route='gpu' AND c.attempts < $1 THEN 'gpu'
				WHEN c.route='gpu' AND $2 THEN 'modulate'
				WHEN ` + resumable + ` THEN 'soniox'
				WHEN ` + mayResend + ` THEN ` + otherVendor + ` END END AS next
		FROM session_chunks c JOIN sessions s USING(uid,session_id)
		WHERE c.state='reserved' AND c.authorized_at IS NOT NULL AND c.lease_until<=statement_timestamp() AND c.result IS NULL
		  AND c.route<>'cohere' -- SweepCohere gives these to their vendor.
		ORDER BY c.uid,c.chunk_key FOR UPDATE OF c SKIP LOCKED
	), failed AS (
		UPDATE session_chunks c SET state='failed',lease_until=NULL,settled_at=statement_timestamp(),paid=true,
			ready_at=CASE WHEN $3 AND ` + secondError + ` THEN statement_timestamp()+interval '24 hours' ELSE c.ready_at END,
			metadata=COALESCE(c.metadata,'{}'::jsonb)||'{"failure_reason":"lease_expired"}'::jsonb || CASE WHEN $3 AND ` + secondError + ` THEN '{"second_error_due":true}'::jsonb ELSE '{}'::jsonb END,
			retention_ambiguous=CASE WHEN c.kind='native_record' THEN true END
		FROM due d WHERE d.next IS NULL AND c.uid=d.uid AND c.chunk_key=d.chunk_key
		RETURNING d.route,d.next,c.capture_end_s-c.capture_start_s AS seconds,` + finalTry + ` AS extra
	), retried AS (
		UPDATE session_chunks c SET state='pending',route=d.next,lease_until=NULL,reservation=NULL,reserved_at=NULL,authorized_at=NULL,
			attempts=CASE WHEN d.next=d.route THEN c.attempts ELSE 0 END,
			ready_at=statement_timestamp()+CASE WHEN d.next=d.route THEN ` + gpuBackoff + ` ELSE interval '0' END,
			metadata=CASE WHEN d.next=d.route THEN c.metadata
				WHEN d.route='gpu' THEN (COALESCE(c.metadata,'{}'::jsonb)-'vendor_spans')||jsonb_build_object('gpu_handover',
					jsonb_build_array(jsonb_build_object('start',0,'end',c.capture_end_s-c.capture_start_s)))
				ELSE (COALESCE(c.metadata,'{}'::jsonb)-'vendor_job')||jsonb_build_object('vendor_resend',CASE WHEN $3 THEN 'error' ELSE 'lease_expired' END) END,
			retention_ambiguous=CASE WHEN c.kind='native_record' THEN true END
		FROM due d WHERE d.next IS NOT NULL AND c.uid=d.uid AND c.chunk_key=d.chunk_key
		RETURNING d.route,d.next,c.capture_end_s-c.capture_start_s AS seconds,` + finalTry + ` AS extra
	) SELECT route,COALESCE(next,''),count(*),COALESCE(sum(seconds),0),count(*) FILTER (WHERE extra) FROM (SELECT * FROM failed UNION ALL SELECT * FROM retried) e GROUP BY 1,2`

// ExpireAuthorized recovers reservations whose worker was lost after its grant,
// even if no compute workers are polling for their route. A GPU chunk retries
// while it has attempts left, then goes to the vendors. A vendor chunk resumes its
// saved Soniox job, or else gets its one resend. The rest settle as failed, once. None of this is metered.
func (s *Store) ExpireAuthorized(ctx context.Context, gpuAttempts int) error {
	rows, err := s.pool.Query(ctx, expireAuthorizedSQL, gpuAttempts, s.SecondTranscriber, s.SecondError)
	if err != nil {
		return err
	}
	type expired struct {
		Route, Next session.Route
		Count       int
		Seconds     float64
		Extra       int
	}
	groups, err := pgx.CollectRows(rows, pgx.RowToStructByPos[expired])
	if err != nil {
		return err
	}
	for _, group := range groups {
		s.observeInterruptedChunks(group.Route, leaseExpired, group.Next != "", group.Count)
		if group.Extra > 0 {
			s.finalOutcome("failed_again", group.Extra)
		}
		if group.Next == "" {
			// A lease that expired with its last try used was paid for and settles failed.
			s.observeSettled(settledAudio{route: group.Route, seconds: group.Seconds}, session.Result{Paid: true, Failed: true})
		} else if group.Next != group.Route { // A chunk that stays on Soniox resumes its paid job.
			s.observeResent(settledAudio{group.Route, group.Seconds, false}, true)
		}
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

func (s *Store) observeVendorFailure(chunk session.Chunk, cause VendorFailure, again bool) {
	s.observeInterruptedChunks(chunk.Route, cause, again, 1)
	if cause == VendorNoWords && s.ObserveNoWords != nil {
		s.ObserveNoWords(chunk, again)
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
