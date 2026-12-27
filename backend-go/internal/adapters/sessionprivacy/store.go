// Package sessionprivacy owns the session log's local privacy decisions.
package sessionprivacy

import (
	"context"
	"crypto/sha256"
	_ "embed"
	"errors"
	"fmt"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

//go:embed migrations/002_privacy.sql
var schema string

//go:embed migrations/003_refresh.sql
var refreshSchema string

//go:embed migrations/004_purge.sql
var purgeSchema string

//go:embed migrations/005_refused_staging.sql
var refusedStagingSchema string

//go:embed migrations/006_publication.sql
var publicationSchema string

//go:embed migrations/007_publication_parked.sql
var publicationParkedSchema string

//go:embed migrations/008_purge_wait.sql
var purgeWaitSchema string

// Store maintains session privacy projections and purge requests in Postgres.
type Store struct {
	pool *pgxpool.Pool
	// DiscardProvisional retires a device witness or an unacknowledged named placeholder.
	DiscardProvisional func(ctx context.Context, uid, id string, device bool) error
}

// New constructs a privacy store using the supplied pool.
func New(pool *pgxpool.Pool) Store { return Store{pool: pool} }

// Check the Ready and PurgeReady dependencies in the catalogs. Even LIMIT 0
// would take read locks on the application tables before the advisory lock. A missing
// deletion trigger would go unnoticed, so its absence always replays.
const privacyCurrent = `SELECT
    obj_description(to_regprocedure('session_publication_targets(timestamptz,integer)'), 'pg_proc')
        IS NOT DISTINCT FROM $1
    AND to_regclass('session_privacy_refresh') IS NOT NULL
    AND EXISTS (SELECT FROM pg_trigger WHERE tgrelid=to_regclass('sessions')
        AND tgname='session_privacy_deleted' AND tgenabled IN ('O','A'))
    AND NOT EXISTS (
        SELECT FROM (VALUES
            ('session_owner_privacy','purge_staging'),
            ('session_chunks','staging_purge_at'),
            ('session_chunks','staging_purge_if_refused_at'),
            ('session_privacy_purges','wait_reason'),
            ('session_chunks','staging_wait_reason'),
            ('session_chunks','staging_wait_since'),
            ('session_external_parts','wait_reason'),
            ('session_external_parts','retry_at'),
            ('session_owner_privacy','withheld_text'),
            ('session_owner_privacy','withheld_since'),
            ('session_owner_privacy','withheld_retry_at'),
            ('session_owner_privacy','withheld_wait_reason')
        ) AS required(tbl,col)
        WHERE NOT EXISTS (SELECT FROM pg_attribute
            WHERE attrelid=to_regclass(tbl) AND attname=col AND NOT attisdropped)
    )`

// Migrate installs the session privacy schema.
func (s Store) Migrate(ctx context.Context) error {
	return pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		// Bound the advisory lock and every DDL wait. A queued trigger change also stalls new writers.
		if _, err := tx.Exec(ctx, "SET LOCAL lock_timeout = '500ms'; SET LOCAL statement_timeout = '120s'"); err != nil {
			return err
		}
		sql := schema + refreshSchema + purgeSchema + refusedStagingSchema + publicationSchema + publicationParkedSchema + purgeWaitSchema
		hash := fmt.Sprintf("%x", sha256.Sum256([]byte(sql)))
		var current bool
		if err := tx.QueryRow(ctx, privacyCurrent, hash).Scan(&current); err != nil || current {
			return err
		}
		if _, err := tx.Exec(ctx, "SELECT pg_advisory_xact_lock(1347375698, 2)"); err != nil {
			return err
		}
		// Another migrator may have finished while we waited.
		if err := tx.QueryRow(ctx, privacyCurrent, hash).Scan(&current); err != nil || current {
			return err
		}
		if _, err := tx.Exec(ctx, sql); err != nil {
			return err
		}
		// COMMENT requires a literal. The hash contains only hexadecimal digits.
		_, err := tx.Exec(ctx, "COMMENT ON FUNCTION session_publication_targets(timestamptz,integer) IS '"+hash+"'")
		return err
	})
}

// Ready checks that the session privacy schema is available.
func (s Store) Ready(ctx context.Context) error {
	_, err := s.pool.Exec(ctx, `SELECT purge_staging,staging_purge_at,staging_purge_if_refused_at FROM
		session_owner_privacy,session_privacy_refresh,session_privacy_purges,session_chunks,
		session_publication_targets(clock_timestamp(), 0) LIMIT 0`)
	return err
}

// PurgeReady checks the columns that only the cleanup worker uses. Uploads do not need them.
func (s Store) PurgeReady(ctx context.Context) error {
	_, err := s.pool.Exec(ctx, `SELECT p.wait_reason,c.staging_wait_reason,c.staging_wait_since,e.wait_reason,e.retry_at,
		o.withheld_text,o.withheld_since,o.withheld_retry_at,o.withheld_wait_reason
		FROM session_privacy_purges p,session_chunks c,session_external_parts e,session_owner_privacy o LIMIT 0`)
	return err
}

// Notice carries a revision of an owner's privacy projection.
type Notice struct {
	UID        string
	Revision   time.Time
	Generation int64
	MemoToken  string
	Refused    bool
	Deleting   bool
	// PurgeStaging means the owner's settings no longer let the server keep audio.
	// With Refused (E2EE), outstanding work ends and its audio goes. A deletion grace
	// period also refuses work, but can restore the outstanding chunks. Without Refused
	// (cloud sync off), new uploads are refused, accepted ones are still transcribed and
	// published, and each recording's audio goes once it is transcribed.
	PurgeStaging bool
}

// ValidID reports whether an identifier can be used in a privacy request.
func ValidID(id string) bool {
	return id != "" && id != "." && id != ".." && len(id) <= 256 &&
		strings.TrimSpace(id) == id && !strings.ContainsAny(id, "/\x00\r\n")
}

// Valid accepts Firestore's microsecond commit timestamps and bounded token data.
func (n Notice) Valid() bool {
	return ValidID(n.UID) && !n.Revision.IsZero() && n.Revision.Nanosecond()%1000 == 0 &&
		n.Generation >= 0 && len(n.MemoToken) <= 128 && !strings.ContainsRune(n.MemoToken, 0) &&
		(!n.Deleting || n.Refused && !n.PurgeStaging)
}

const applyNotice = `INSERT INTO session_owner_privacy(uid, revision, generation, memo_token, refused, deleting, purge_staging)
	VALUES ($1,$2,$3,$4,$5,$6,$7)
	ON CONFLICT (uid) DO UPDATE SET revision=excluded.revision, generation=excluded.generation,
		memo_token=excluded.memo_token, refused=excluded.refused, deleting=excluded.deleting,
		purge_staging=excluded.purge_staging
	WHERE session_owner_privacy.revision < excluded.revision OR
		(session_owner_privacy.revision=excluded.revision AND excluded.purge_staging
		 AND session_owner_privacy.refused AND NOT session_owner_privacy.deleting
		 AND NOT session_owner_privacy.purge_staging)`

// Apply ignores retries and stale pushes. A refresh can add the staging duty
// to a refusal delivered at the same revision by a sender without that field,
// and finds transcribed audio that settled beside a sync-off notice.
func (s Store) Apply(ctx context.Context, notice Notice) error {
	if !notice.Valid() {
		return errors.New("invalid owner privacy notice")
	}
	return pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		if _, err := tx.Exec(ctx, "SELECT pg_advisory_xact_lock("+ownerLockKey+")", notice.UID); err != nil {
			return err
		}
		result, err := tx.Exec(ctx, applyNotice, notice.UID, notice.Revision, notice.Generation,
			notice.MemoToken, notice.Refused, notice.Deleting, notice.PurgeStaging)
		if err != nil {
			return err
		}
		if err = lockOwnerChunks(ctx, tx, notice, result.RowsAffected() != 0); err != nil {
			return err
		}
		if _, err = tx.Exec(ctx, purgeTranscribedSQL, notice.UID); err != nil || result.RowsAffected() == 0 {
			return err
		}
		if notice.Deleting {
			// Fencing the chunks drops their leases, so record how long a worker can still
			// upload a result before the owner's staging prefix is swept.
			if _, err = tx.Exec(ctx, enqueueAccountPurge, notice.UID); err != nil {
				return err
			}
		}
		if notice.Refused {
			if fenceErr := fenceChunks(ctx, tx, notice.UID, notice.PurgeStaging); fenceErr != nil {
				return fenceErr
			}
		}
		return liftDuties(ctx, tx, notice)
	})
}

// purgeTranscribedSQL schedules the audio that an owner with cloud sync off no longer needs. The
// settlement of a later chunk schedules its own.
const purgeTranscribedSQL = `WITH due AS (
	SELECT c.chunk_key FROM session_chunks c JOIN session_owner_privacy o USING(uid)
	WHERE c.uid=$1 AND o.purge_staging AND NOT o.refused
	  AND c.state='complete' AND c.object_uri IS NOT NULL AND c.staging_purge_at IS NULL
	ORDER BY c.chunk_key FOR NO KEY UPDATE OF c)
	UPDATE session_chunks c SET staging_purge_at=statement_timestamp()
	FROM due WHERE c.uid=$1 AND c.chunk_key=due.chunk_key`

// liftDuties drops the cleanup that only a refusal or a deletion owed.
func liftDuties(ctx context.Context, tx pgx.Tx, notice Notice) error {
	if notice.Deleting {
		return nil
	}
	if _, err := tx.Exec(ctx, "DELETE FROM session_privacy_purges WHERE uid=$1 AND conversation_id=''", notice.UID); err != nil || notice.Refused {
		return err
	}
	_, err := tx.Exec(ctx, `WITH lifted AS (SELECT chunk_key FROM session_chunks
			WHERE uid=$1 AND staging_purge_if_refused_at IS NOT NULL ORDER BY chunk_key FOR NO KEY UPDATE)
		UPDATE session_chunks c SET staging_purge_if_refused_at=NULL
		FROM lifted WHERE c.uid=$1 AND c.chunk_key=lifted.chunk_key`, notice.UID)
	return err
}

// lockOwnerChunks takes every chunk that the steps of a refusal may change, by key as other writers do
// (sessionstore README, "Lock order"). One step's chunks can sort before those of the step before it.
func lockOwnerChunks(ctx context.Context, tx pgx.Tx, notice Notice, changed bool) error {
	if !changed || !notice.Refused {
		return nil
	}
	_, err := tx.Exec(ctx, `SELECT FROM session_chunks c LEFT JOIN sessions s USING(uid,session_id)
		WHERE c.uid=$1 AND (c.state='reserved' OR ($2 AND c.state='pending')
			OR (c.result IS NOT NULL AND (c.state='failed' OR ($2 AND c.state='complete' AND c.result_revision>s.flushed)))
			OR ($2 AND c.state IN ('complete','failed') AND c.object_uri IS NOT NULL AND c.staging_purge_at IS NULL))
		ORDER BY c.chunk_key FOR UPDATE OF c`, notice.UID, notice.PurgeStaging)
	return err
}

func fenceChunks(ctx context.Context, tx pgx.Tx, uid string, purgeStaging bool) error {
	// A protection refusal retires outstanding chunks while preserving upload
	// receipts. A vendor transcript saved on a reservation was never published,
	// so it is withheld for the cleanup to erase. Remember the lease of a paid
	// reservation fenced by a notice that lacks the policy reason, so a later
	// projection can safely schedule cleanup.
	// The owner is not metered: only a completed chunk counts.
	_, err := tx.Exec(ctx, `WITH old AS (
		SELECT uid,chunk_key,result FROM session_chunks
		WHERE uid=$1 AND (state='reserved' OR ($2 AND state='pending')) FOR UPDATE
	), withheld AS (`+saveWithheldSQL+`)
	UPDATE session_chunks c SET
			state=CASE WHEN $2 OR authorized_at IS NOT NULL THEN 'failed' ELSE 'pending' END,
			lease_until=NULL,paid=c.paid OR authorized_at IS NOT NULL,result=NULL,
			settled_at=CASE WHEN $2 OR authorized_at IS NOT NULL THEN statement_timestamp() END,
			staging_purge_at=CASE WHEN $2 AND object_uri IS NOT NULL THEN
				CASE WHEN authorized_at IS NOT NULL THEN
					GREATEST(statement_timestamp(), LEAST(lease_until,statement_timestamp()+interval '15 minutes'))
				ELSE statement_timestamp() END END,
			staging_purge_if_refused_at=CASE WHEN NOT $2 AND authorized_at IS NOT NULL AND object_uri IS NOT NULL THEN
				GREATEST(statement_timestamp(), LEAST(lease_until,statement_timestamp()+interval '15 minutes')) END,
			reservation=CASE WHEN authorized_at IS NOT NULL THEN reservation END,
			reserved_at=CASE WHEN authorized_at IS NOT NULL THEN reserved_at END
		FROM old WHERE c.uid=old.uid AND c.chunk_key=old.chunk_key`, uid, purgeStaging)
	if err == nil {
		// Includes receipts on chunks that failed before this refusal.
		_, err = tx.Exec(ctx, withholdSQL, uid, purgeStaging)
	}
	if err == nil && purgeStaging {
		// An expired reservation may already be failed and accounted for, and a
		// transcribed chunk keeps its source audio.
		// Schedule its cleanup without touching usage or an existing purge due time.
		// It is never due before now, so its age counts from this refusal.
		_, err = tx.Exec(ctx, `UPDATE session_chunks
			SET staging_purge_at=GREATEST(staging_purge_if_refused_at,statement_timestamp()),
				staging_purge_if_refused_at=NULL
			WHERE uid=$1 AND state IN ('failed','complete') AND object_uri IS NOT NULL AND staging_purge_at IS NULL`, uid)
	}
	return err
}
