package sessionstore

import (
	"context"
	"encoding/json"
	"errors"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// RecordVendorReceipt commits the normalized reply under the one-shot grant
// before the vendor copy is removed. Accounting stays in settle.
func (s *Store) RecordVendorReceipt(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, token string, result session.Result) error {
	if err := a.Err(); err != nil {
		return err
	}
	if !result.Paid || result.Failed || result.Payload == nil || !(result.SpeechSeconds > 0 && result.SpeechSeconds <= 7200) {
		return session.ErrInvalid
	}
	tag, err := s.pool.Exec(ctx, `UPDATE session_chunks SET result=$4,speech_seconds=$5,paid=true
		WHERE uid=$1 AND chunk_key=$2 AND reservation=$3 AND state='reserved' AND authorized_at IS NOT NULL
		  AND route IN ('soniox','modulate') AND result IS NULL AND $5 <= capture_end_s-capture_start_s+0.0000625`,
		a.Tenant(), key, token, result.Payload, result.SpeechSeconds)
	if err == nil && tag.RowsAffected() == 0 {
		return session.ErrLease
	}
	return err
}

const replayReceiptSQL = `SELECT uid,chunk_key,reservation,result,speech_seconds,paid FROM session_chunks
			WHERE state='reserved' AND authorized_at IS NOT NULL AND result IS NOT NULL
			  AND (route=$1 OR ($1='' AND lease_until<=statement_timestamp()))
			ORDER BY lease_until LIMIT 1 FOR UPDATE SKIP LOCKED`

// ReplayVendorReceipt settles one saved reply without another grant or upload.
// An empty route limits the expiry sweep to abandoned reservations.
func (s *Store) ReplayVendorReceipt(ctx context.Context, route session.Route) (bool, error) {
	var changed bool
	var actual session.Route
	var uid, charged string
	var key session.IdempotencyKey
	var audio settledAudio
	var result session.Result
	err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		var token string
		err := tx.QueryRow(ctx, replayReceiptSQL, route).
			Scan(&uid, &key, &token, &result.Payload, &result.SpeechSeconds, &result.Paid)
		if errors.Is(err, pgx.ErrNoRows) {
			return nil
		}
		if err != nil {
			return err
		}
		var handles []string
		changed, err = s.settle(ctx, tx, uid, key, token, result, &handles, &actual, &charged, &audio)
		if err != nil || !changed || s.KeepStagedAudio {
			return err
		}
		// The original worker may never reach its staging delete. Commit
		// the owner-scoped purge obligation with the recovered result.
		_, err = tx.Exec(ctx, `UPDATE session_chunks SET staging_purge_at=statement_timestamp()
			WHERE uid=$1 AND chunk_key=$2 AND reservation=$3 AND object_uri IS NOT NULL`, uid, key, token)
		return err
	})
	if changed && err == nil && charged != "" {
		s.releaseReplayed(ctx, uid, charged)
	}
	if changed && err == nil && s.observeRoute != nil {
		s.observeRoute(actual, "settled")
	}
	if changed && err == nil && s.ObserveCompleted != nil {
		s.ObserveCompleted("complete", 1)
	}
	if changed && err == nil {
		s.observeSettled(audio, result)
	}
	return changed && err == nil, err
}

// Settle applies the result, dirty revision and accounting as one transaction.
func (s *Store) Settle(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, token string, result session.Result) (bool, error) {
	if err := a.Err(); err != nil {
		return false, err
	}
	if token == "" || !(result.SpeechSeconds >= 0 && result.SpeechSeconds <= 7200) ||
		(result.SpeechSeconds > 0 && result.Payload == nil) || (result.Payload != nil && !json.Valid(result.Payload)) {
		return false, session.ErrInvalid
	}
	var changed bool
	var charged string
	var route session.Route
	var audio settledAudio
	uid := a.Tenant()
	var handles []string
	err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		updated, err := s.settle(ctx, tx, uid, key, token, result, &handles, &route, &charged, &audio)
		changed = updated
		return err
	})
	if changed && err == nil && charged != "" {
		s.releaseSettled(ctx, a, charged)
	}
	if changed && err == nil {
		s.afterSettle(route, result, audio)
	}
	// A transcript is not terminal until its revision has been published.
	if changed && err == nil && len(handles) > 0 && (result.Failed || result.Payload == nil) && s.ReceiptCandidates != nil {
		s.ReceiptCandidates(ctx, uid, handles)
	}
	if changed && err == nil && !result.Failed && s.ObserveCompleted != nil {
		s.ObserveCompleted("complete", 1)
	}
	return changed && err == nil, err
}

// Do not infer a refund from a recovery mark. An older settler may already
// have published the debit or deferred it for repeat detection. Return only
// this chunk's outstanding reservation, in the transaction suppressing both
// receipts. Even an old reconciler respects free_settled after a crash.
func releaseWaived(ctx context.Context, tx pgx.Tx, uid string, key session.IdempotencyKey, period string) error {
	_, err := tx.Exec(ctx, `WITH waived AS (
    UPDATE session_chunks SET metadata=metadata||'{"free_settled":true}'::jsonb
    WHERE uid=$1 AND chunk_key=$2 AND metadata->>'free_period'=$3
      AND metadata ? 'free_reserved' AND NOT metadata ? 'free_settled'
    RETURNING (metadata->>'free_reserved')::float8 AS reserved)
    UPDATE session_audio_reservations r SET seconds=GREATEST(0,r.seconds-w.reserved) FROM waived w
    WHERE r.uid=$1 AND r.request_key=$4`, uid, key, period, grantKey+period)
	return err
}

// Introductory grants reserve the full capture duration, even across month
// boundaries. Consume the admission receipt once, in the same transaction
// that publishes speech. A failed state cancels its receipt in the database.
func settleIntro(ctx context.Context, tx pgx.Tx, uid string, key session.IdempotencyKey, billed float64) error {
	_, err := tx.Exec(ctx, `WITH returned AS (
    UPDATE session_chunks c SET intro_receipt=NULL FROM session_audio_reservations r
    WHERE c.uid=$1 AND c.chunk_key=$2
      AND r.uid=c.uid AND r.request_key=c.intro_receipt AND r.request_key='intro:'||r.period
    RETURNING r.request_key, c.capture_end_s-c.capture_start_s AS duration)
    UPDATE session_audio_reservations r SET seconds=GREATEST(0,r.seconds-GREATEST(0,g.duration-$3::float8))
    FROM returned g WHERE r.uid=$1 AND r.request_key=g.request_key`, uid, key, billed)
	return err
}

// A closed grant can also be an expired attempt. A transcript is durable
// only at its own revision. Silence and repeated failure reports carry no text.
const matchingSettlement = `state=$4 AND
    (CASE WHEN $5 THEN result IS NOT NULL AND result_revision >= 1
          ELSE result IS NULL AND (result_revision IS NULL OR kind='native_record') AND speech_seconds=0 END)`

// keepNoAudio is true for a chunk whose audio must go once it is transcribed: its owner has cloud sync off.
const keepNoAudio = `(c.object_uri IS NOT NULL AND EXISTS (SELECT FROM session_owner_privacy o WHERE o.uid=c.uid AND o.purge_staging))`

const settleSQL = `UPDATE session_chunks c SET state=$4,result=$5,speech_seconds=$6,paid=$7,
		ready_at=CASE WHEN $10 AND ` + secondError + ` THEN statement_timestamp()+interval '24 hours' ELSE c.ready_at END,
		metadata=CASE WHEN $8 THEN COALESCE(metadata,'{}'::jsonb) || '{"speech_detected_no_text":true}'::jsonb
			WHEN $9<>'' THEN COALESCE(metadata,'{}'::jsonb) || jsonb_build_object('failure_reason',$9::text)
			|| CASE WHEN $10 AND ` + secondError + ` THEN '{"second_error_due":true}'::jsonb ELSE '{}'::jsonb END ELSE metadata END,
        lease_until=NULL,settled_at=clock_timestamp(),
		staging_purge_at=CASE WHEN $4='complete' AND ` + keepNoAudio + ` THEN statement_timestamp() ELSE c.staging_purge_at END
		WHERE uid=$1 AND chunk_key=$2 AND reservation=$3 AND state='reserved' AND authorized_at IS NOT NULL
		  AND $6 <= capture_end_s-capture_start_s+0.0000625
		RETURNING CASE WHEN COALESCE(c.metadata ? 'gpu_handover',false) THEN 'gpu' ELSE COALESCE(route,'') END,session_id,CASE WHEN c.kind='external_upload' THEN c.upload_ids END,` + byokChunk + `,
		c.service_recovery IS TRUE, c.allowance_waited IS DISTINCT FROM false, c.intro_receipt IS NOT NULL, c.kind='external_upload' AND NOT (COALESCE(c.metadata ? 'journal_generation',false) OR COALESCE(c.metadata ? 'journal_content',false) OR COALESCE(c.metadata ? 'hold_content',false)),
		COALESCE(c.metadata->'fresh'='true'::jsonb,false),
		COALESCE(c.metadata->>'free_period',to_char(c.received_at AT TIME ZONE 'UTC','YYYY-MM')),COALESCE(c.metadata->>'free_period',''),
		COALESCE(c.route,''),c.capture_end_s-c.capture_start_s,COALESCE(c.metadata ? 'recovery_metered',false),
        ` + oneIPhone + ` AND NOT COALESCE(c.metadata->'untrusted_capture'='true'::jsonb,false),(c.kind='native_record' OR c.result IS NOT NULL),` + finalTry

// retriesVendor is true for a vendor failure that may get one more try a day later.
func (s *Store) retriesVendor(result session.Result) bool {
	return result.Failed && result.VendorError && s.SecondError
}

// settlementTerms come from the same fenced update that consumes the lease.
type settlementTerms struct {
	recovered, exhausted, intro, ordinary, fresh, dated bool
	period                                              string
}

// settleSpeech adjusts reservations and reports whether the repeat check
// still owes a decision. The caller has already metered the gross cost.
func (s *Store) settleSpeech(ctx context.Context, tx pgx.Tx, uid string, key session.IdempotencyKey, terms settlementTerms, charged string, seconds float64) (bool, error) {
	// Issued introductory receipts remain binding after switch-off.
	waived := waiveRepeat(s.WaiveServiceRecovery || terms.intro, terms.ordinary, terms.recovered, terms.exhausted)
	if terms.intro && terms.ordinary {
		kept := seconds
		if waived {
			kept = 0
		}
		if err := settleIntro(ctx, tx, uid, key, kept); err != nil {
			return false, err
		}
	}
	if waived && charged != "" {
		return false, releaseWaived(ctx, tx, uid, key, charged)
	}
	if waived || !terms.ordinary || seconds <= 0 {
		return false, nil
	}
	if charged != "" && terms.dated && !s.DisableRepeatCheck {
		return true, nil
	}
	return false, recordSpeech(ctx, tx, uid, terms.period, seconds, terms.fresh, charged != "")
}

// settle also returns the month whose claim reserved the chunk's seconds, empty when none did.
func (s *Store) settle(ctx context.Context, tx pgx.Tx, uid string, key session.IdempotencyKey, token string, result session.Result, handles *[]string, route *session.Route, charged *string, audio *settledAudio) (bool, error) {
	state := session.Complete
	if result.Failed {
		state = session.Failed
	}
	var sid string
	var byok, publish, counted bool
	var terms settlementTerms
	var due bool
	err := tx.QueryRow(ctx, settleSQL, uid, key, token, state, result.Payload, result.SpeechSeconds, result.Paid, result.SpeechDetectedNoText, result.FailureReason, s.retriesVendor(result)).Scan(route, &sid, handles, &byok, &terms.recovered, &terms.exhausted, &terms.intro, &terms.ordinary, &terms.fresh, &terms.period, charged, &audio.route, &audio.seconds, &counted, &terms.dated, &publish, &audio.extra)
	if errors.Is(err, pgx.ErrNoRows) {
		var same bool
		readErr := tx.QueryRow(ctx, `SELECT EXISTS (SELECT FROM session_chunks
			WHERE uid=$1 AND chunk_key=$2 AND reservation=$3 AND settled_at IS NOT NULL
			  AND `+matchingSettlement+`)`, uid, key, token, state, result.Payload != nil).Scan(&same)
		if readErr == nil && !same {
			return false, session.ErrLease
		}
		return false, readErr
	}
	if err != nil {
		return false, err
	}
	// A BYOK chunk keeps its own speech_seconds and paid mark as cost evidence,
	// but owner_usage meters platform funding only. A chunk is metered once, when
	// it completes: the owner never pays for a failed or repeated send.
	if !byok && !result.Failed {
		result.Paid = result.Paid && !counted
		if writeErr := meterOwner(ctx, tx, uid, result); writeErr != nil {
			return false, writeErr
		}
		due, err = s.settleSpeech(ctx, tx, uid, key, terms, *charged, result.SpeechSeconds)
		if err != nil {
			return false, err
		}
	}
	// Native silence replaces provisional text and can complete a sealed Finish.
	if publish && !result.Failed {
		// Flush takes the same session lock. Record which side of that flush
		// this result belongs to, even when chunks settle concurrently.
		_, err = tx.Exec(ctx, `WITH advanced AS (
			UPDATE sessions SET revision=revision+1,`+reopenEmptySQL+`,
				dirty_since=COALESCE(dirty_since,clock_timestamp()),last_result_at=clock_timestamp()
			WHERE uid=$1 AND session_id=$2 AND deleted_at IS NULL RETURNING revision
		)
		UPDATE session_chunks SET result_revision=(SELECT revision FROM advanced),
            metadata=CASE WHEN $4 THEN metadata||'{"speech_due":true}'::jsonb ELSE metadata END,
			backfill_revision=CASE WHEN metadata ? 'journal_content' OR metadata ? 'hold_content'
				THEN COALESCE((SELECT revision FROM advanced),0) ELSE backfill_revision END
		WHERE uid=$1 AND chunk_key=$3`, uid, sid, key, due)
	}
	return true, err
}

// byokChunk is true for a chunk the edge admitted with BYOK funding. Funding
// is stamped into metadata from the signed owner proof, never the body.
const byokChunk = "COALESCE(c.metadata->>'funding'='byok',false)"

// recordSpeech adds the settled speech seconds of an ordinary sync chunk to the
// receipts of the month the chunk was admitted in: all of it; the fresh
// (live-lane) part, because fair use meters the two lanes apart; and the part
// that was reserved under the owner's monthly claim, which is what the edge
// adds back so those seconds are not taken off twice. Receipts only grow: the
// usage publisher takes differences from its own cursor, so a repeated or
// concurrent publish never charges twice.
func recordSpeech(ctx context.Context, tx pgx.Tx, uid, period string, seconds float64, fresh, metered bool) error {
	keys := []string{speechKey}
	if fresh {
		keys = append(keys, freshKey)
	}
	if metered {
		keys = append(keys, meteredKey)
	}
	_, err := tx.Exec(ctx, `INSERT INTO session_audio_reservations(uid,request_key,period,state,seconds)
 SELECT $1,k||$2::text,$2,'none',$3 FROM unnest($4::text[]) AS k
 ON CONFLICT(uid,request_key) DO UPDATE SET seconds=session_audio_reservations.seconds+excluded.seconds`,
		uid, period, seconds, keys)
	return err
}

// OwnerSpeech is every month's ordinary platform speech seconds this engine
// settled for the owner, in all, in the fresh lane and under the monthly claim.
// Erasing the owner removes it, so it can fall.
func (s *Store) OwnerSpeech(ctx context.Context, uid string) (all, fresh, metered map[string]float64, err error) {
	if resolveErr := s.resolveSpeech(ctx, uid); resolveErr != nil {
		// A later publish retries. Always return the committed receipts.
		if s.observeReleaseFailed != nil {
			s.observeReleaseFailed()
		}
	}
	rows, err := s.pool.Query(ctx, `SELECT request_key,period,seconds FROM session_audio_reservations
 WHERE uid=$1 AND request_key ~ $2`, uid, usageKeys)
	if err != nil {
		return nil, nil, nil, err
	}
	defer rows.Close()
	all, fresh, metered = map[string]float64{}, map[string]float64{}, map[string]float64{}
	for rows.Next() {
		var key, period string
		var seconds float64
		if err := rows.Scan(&key, &period, &seconds); err != nil {
			return nil, nil, nil, err
		}
		switch {
		case strings.HasPrefix(key, freshKey):
			fresh[period] = seconds
		case strings.HasPrefix(key, meteredKey):
			metered[period] = seconds
		case strings.HasPrefix(key, speechKey):
			all[period] = seconds
		}
	}
	return all, fresh, metered, rows.Err()
}

// waitingSQL counts each file in the month it is charged to. For these that month is not certain
// yet, so they count in every month around now and in those of the decisions still current too:
//   - a held one goes to the month of the decision that releases it, or to its own when the
//     release is funded;
//   - so does one whose hold ran out, while a covered release can still reopen it;
//   - one that was over the cap is charged by Python, with its whole hold, to the latest month in it.
const waitingSQL = `WITH files AS (
 SELECT COALESCE(c.metadata->>'hold_period',c.metadata->>'free_period',to_char(c.received_at AT TIME ZONE 'UTC','YYYY-MM')) AS period,
 CASE WHEN c.state='complete' THEN c.speech_seconds ELSE c.capture_end_s-c.capture_start_s END AS seconds,
 c.state='failed' OR c.metadata ? 'hold_content' OR (c.state='pending' AND ` + parkedChunk + `) AS open
 FROM session_chunks c WHERE c.uid=$1 AND c.kind='external_upload' AND NOT ` + byokChunk + `
 AND (c.state IN ('pending','reserved') OR (` + expiredHold + ` AND ` + copyKept + `)
  OR (c.state='complete' AND (c.metadata ? 'speech_due' OR (c.metadata ? 'hold_content' AND c.settled_at>=to_timestamp($5)))))
 ), months AS (
 SELECT to_char(to_timestamp(at) AT TIME ZONE 'UTC','YYYY-MM') AS period FROM unnest(ARRAY[$3::float8,$4::float8]) AS at
 UNION SELECT period FROM session_audio_reservations WHERE uid=$1 AND request_key=$2||period AND seconds>=$3::float8)
 SELECT period,sum(seconds) FROM (SELECT period,seconds FROM files
 UNION ALL SELECT m.period,f.seconds FROM files f JOIN months m ON m.period<>f.period WHERE f.open) AS waiting GROUP BY period`

const (
	// waitingKept is how long a caller may use an answer: a month that begins meanwhile is in it.
	waitingKept = 5 * time.Minute
	// waitingLate is how much later than expected a charge may come. An upload can bring a decision
	// for the month its request began in, and a release can commit after its decision ran out.
	waitingLate = time.Hour
	// waitingHold is how long after its transcript a file that was over the cap stays in the answer.
	// Python writes its reservation for the hold right after handing it over. When that fails, a
	// later sweep does it, unless the plan or the month ended: then the file waits for its owner to
	// ask again and is in neither.
	waitingHold = 24 * time.Hour
)

// OwnerWaiting is the most the owner's files can still add to each month without a new file or a
// failed one that is sent again. A caller that needs both reads this before OwnerSpeech: a file that
// settles in between is then in both, never in neither.
//
// What was over the cap is charged by Python. Its reservation has it until then, so a caller has to
// look there too, after this. The answer has such a file only for the time before the reservation.
func (s *Store) OwnerWaiting(ctx context.Context, uid string, now time.Time) (map[string]float64, error) {
	since := float64(now.Add(-waitingLate).Unix())
	rows, err := s.pool.Query(ctx, waitingSQL, uid, claimAtKey, since, float64(now.Add(waitingKept).Unix()), float64(now.Add(-waitingHold).Unix()))
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	waiting := map[string]float64{}
	for rows.Next() {
		var period string
		var seconds float64
		if err := rows.Scan(&period, &seconds); err != nil {
			return nil, err
		}
		waiting[period] = seconds
	}
	return waiting, rows.Err()
}

func meterOwner(ctx context.Context, tx pgx.Tx, uid string, result session.Result) error {
	var calls int64
	if result.Paid {
		calls = 1
	}
	_, err := tx.Exec(ctx, `INSERT INTO owner_usage(uid,speech_seconds,paid_calls) VALUES ($1,$2,$3)
		ON CONFLICT(uid) DO UPDATE SET speech_seconds=owner_usage.speech_seconds+excluded.speech_seconds,
		paid_calls=owner_usage.paid_calls+excluded.paid_calls`, uid, result.SpeechSeconds, calls)
	return err
}
