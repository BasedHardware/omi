package sessionstore

import (
	"context"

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
	// vendorRecovered is a chunk an older worker failed after its first vendor send.
	vendorRecovered VendorFailure = "recovered"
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

const resendSQL = `WITH moved AS (
		UPDATE session_chunks c SET state='pending',route=` + otherVendor + `,attempts=0,reservation=NULL,reserved_at=NULL,
			lease_until=NULL,authorized_at=NULL,ready_at=statement_timestamp(),
			metadata=COALESCE(c.metadata,'{}'::jsonb)||jsonb_build_object('vendor_resend',$5::text)
		FROM sessions s
		WHERE c.authorized_at IS NOT NULL AND c.result IS NULL AND ` + mayResend + ` AND ` + liveComputeReservation + `
		  AND ` + visibleSession + ` AND ` + recordEligible + `
		RETURNING c.uid,` + byokChunk + ` AS byok,` + handedOver + ` AS handed
	), metered AS (
		INSERT INTO owner_usage(uid,paid_calls) SELECT uid,1 FROM moved WHERE $4 AND NOT byok
		ON CONFLICT(uid) DO UPDATE SET paid_calls=owner_usage.paid_calls+excluded.paid_calls
	) SELECT count(*),COALESCE(bool_or(handed),false) FROM moved`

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
	var moved int
	var handed bool
	if err = s.pool.QueryRow(ctx, resendSQL, a.Tenant(), key, token, paid, string(cause)).Scan(&moved, &handed); err != nil {
		return false, err
	}
	if moved == 1 {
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

// No bill follows a lost GPU grant, so a retried one is not metered. A lost
// vendor grant counts as one paid call whether or not the chunk is sent again.
const expireAuthorizedSQL = `WITH due AS (
		SELECT c.uid,c.chunk_key,c.route,` + visibleSession + ` AND ` + recordEligible + `
			AND CASE WHEN c.route='gpu' THEN c.attempts < $1 ELSE ` + mayResend + ` END AS again
		FROM session_chunks c JOIN sessions s USING(uid,session_id)
		WHERE c.state='reserved' AND c.authorized_at IS NOT NULL AND c.lease_until<=statement_timestamp() AND c.result IS NULL
		ORDER BY c.uid,c.chunk_key FOR UPDATE OF c SKIP LOCKED
	), expired AS (
		UPDATE session_chunks c SET lease_until=NULL,
			state=CASE WHEN d.again THEN 'pending' ELSE 'failed' END,
			settled_at=CASE WHEN NOT d.again THEN statement_timestamp() END,
			paid=NOT d.again,
			reservation=CASE WHEN NOT d.again THEN c.reservation END,
			reserved_at=CASE WHEN NOT d.again THEN c.reserved_at END,
			authorized_at=CASE WHEN NOT d.again THEN c.authorized_at END,
			route=CASE WHEN d.again AND c.route<>'gpu' THEN ` + otherVendor + ` ELSE c.route END,
			attempts=CASE WHEN d.again AND c.route<>'gpu' THEN 0 ELSE c.attempts END,
			ready_at=CASE WHEN NOT d.again THEN c.ready_at
				ELSE statement_timestamp()+CASE WHEN c.route='gpu' THEN ` + gpuBackoff + ` ELSE interval '0' END END,
			metadata=CASE WHEN d.again AND c.route='gpu' THEN c.metadata
				ELSE COALESCE(c.metadata,'{}'::jsonb)||jsonb_build_object(CASE WHEN d.again THEN 'vendor_resend' ELSE 'failure_reason' END,'lease_expired') END,
			retention_ambiguous=CASE WHEN c.kind='native_record' THEN true END
		FROM due d WHERE c.uid=d.uid AND c.chunk_key=d.chunk_key
		RETURNING c.uid,d.route,d.again,` + byokChunk + ` AS byok
	), metered AS (
		INSERT INTO owner_usage(uid,paid_calls) SELECT uid,count(*) FROM expired
			WHERE NOT byok AND NOT (again AND route='gpu') GROUP BY uid ORDER BY uid
		ON CONFLICT(uid) DO UPDATE SET paid_calls=owner_usage.paid_calls+excluded.paid_calls
	) SELECT route,again,count(*) FROM expired GROUP BY route,again`

// ExpireAuthorized recovers reservations whose worker was lost after its grant,
// even if no compute workers are polling for their route. A GPU chunk retries
// while it has attempts left and a vendor chunk gets its one resend. The rest
// settle as failed, once. A BYOK chunk keeps its paid mark as cost evidence but
// is not metered against the owner.
func (s *Store) ExpireAuthorized(ctx context.Context, gpuAttempts int) error {
	rows, err := s.pool.Query(ctx, expireAuthorizedSQL, gpuAttempts)
	if err != nil {
		return err
	}
	type expired struct {
		Route session.Route
		Again bool
		Count int
	}
	groups, err := pgx.CollectRows(rows, pgx.RowToStructByPos[expired])
	if err != nil {
		return err
	}
	for _, group := range groups {
		s.observeInterruptedChunks(group.Route, leaseExpired, group.Again, group.Count)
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
