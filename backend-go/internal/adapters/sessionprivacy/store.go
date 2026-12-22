// Package sessionprivacy owns the session log's local privacy decisions.
package sessionprivacy

import (
	"context"
	_ "embed"
	"errors"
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

//go:embed migrations/008_publication_rebind.sql
var publicationRebindSchema string

// Store maintains session privacy projections and purge requests in Postgres.
type Store struct {
	pool *pgxpool.Pool
	// DiscardRebind retires an unpublished placeholder when its original is purged.
	DiscardRebind func(ctx context.Context, uid, id string) error
}

// New constructs a privacy store using the supplied pool.
func New(pool *pgxpool.Pool) Store { return Store{pool: pool} }

// Migrate installs the session privacy schema.
func (s Store) Migrate(ctx context.Context) error {
	return pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		if _, err := tx.Exec(ctx, "SELECT pg_advisory_xact_lock(1347375698, 2)"); err != nil {
			return err
		}
		_, err := tx.Exec(ctx, schema+refreshSchema+purgeSchema+refusedStagingSchema+publicationSchema+publicationParkedSchema+publicationRebindSchema)
		return err
	})
}

// Ready checks that the session privacy schema is available.
func (s Store) Ready(ctx context.Context) error {
	_, err := s.pool.Exec(ctx, `SELECT purge_staging,staging_purge_at,staging_purge_if_refused_at FROM
		session_owner_privacy,session_privacy_refresh,session_privacy_purges,session_chunks,
		session_publication_targets(clock_timestamp(), 0) LIMIT 0`)
	if err != nil {
		return err
	}
	// An older migrator can reinstall 007 under the same function signature.
	var current bool
	if err = s.pool.QueryRow(ctx, `SELECT strpos(pg_get_functiondef(
        'session_publication_targets(timestamptz,integer)'::regprocedure),$1)>0
        AND strpos(pg_get_functiondef('queue_session_privacy_purge()'::regprocedure),'conversation_id=NEW.session_id')>0`, publicationPurgeMatch).Scan(&current); err != nil {
		return err
	}
	if !current {
		return errors.New("session privacy publication fence missing: run sessionprivacy.Migrate")
	}
	return nil
}

// Notice carries a revision of an owner's privacy projection.
type Notice struct {
	UID        string
	Revision   time.Time
	Generation int64
	MemoToken  string
	Refused    bool
	Deleting   bool
	// PurgeStaging identifies a user policy refusal. A deletion grace
	// period also refuses work, but can restore the outstanding chunks.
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
		(!n.Deleting || n.Refused) && (!n.PurgeStaging || n.Refused && !n.Deleting)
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
// to a refusal delivered at the same revision by a sender without that field.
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
		if err != nil || result.RowsAffected() == 0 {
			return err
		}
		if notice.Refused {
			if fenceErr := fenceChunks(ctx, tx, notice.UID, notice.PurgeStaging); fenceErr != nil {
				return fenceErr
			}
		}
		if notice.Deleting {
			_, err = tx.Exec(ctx, enqueuePurge, notice.UID, "")
		} else {
			_, err = tx.Exec(ctx, "DELETE FROM session_privacy_purges WHERE uid=$1 AND conversation_id=''", notice.UID)
		}
		if err == nil && !notice.Refused {
			_, err = tx.Exec(ctx, `UPDATE session_chunks SET staging_purge_if_refused_at=NULL
				WHERE uid=$1 AND staging_purge_if_refused_at IS NOT NULL`, notice.UID)
		}
		return err
	})
}

func fenceChunks(ctx context.Context, tx pgx.Tx, uid string, purgeStaging bool) error {
	// A policy refusal retires outstanding chunks while preserving upload
	// receipts. A vendor transcript saved on a reservation was never published
	// and is erased with it. Remember the lease of a paid reservation fenced by
	// a notice that lacks the policy reason, so a later projection can safely
	// schedule cleanup.
	_, err := tx.Exec(ctx, `WITH fenced AS (
		UPDATE session_chunks SET
			state=CASE WHEN $2 OR authorized_at IS NOT NULL THEN 'failed' ELSE 'pending' END,
			lease_until=NULL,paid=(authorized_at IS NOT NULL),result=NULL,
			settled_at=CASE WHEN $2 OR authorized_at IS NOT NULL THEN statement_timestamp() END,
			staging_purge_at=CASE WHEN $2 AND object_uri IS NOT NULL THEN
				CASE WHEN authorized_at IS NOT NULL THEN
					GREATEST(statement_timestamp(), LEAST(lease_until,statement_timestamp()+interval '15 minutes'))
				ELSE statement_timestamp() END END,
			staging_purge_if_refused_at=CASE WHEN NOT $2 AND authorized_at IS NOT NULL AND object_uri IS NOT NULL THEN
				GREATEST(statement_timestamp(), LEAST(lease_until,statement_timestamp()+interval '15 minutes')) END,
			reservation=CASE WHEN authorized_at IS NOT NULL THEN reservation END,
			reserved_at=CASE WHEN authorized_at IS NOT NULL THEN reserved_at END
		WHERE uid=$1 AND (state='reserved' OR ($2 AND state='pending'))
		RETURNING uid,paid,COALESCE(metadata->>'funding'='byok',false) AS byok
	)
	-- BYOK chunks keep their paid mark but are not metered against the owner.
	INSERT INTO owner_usage(uid,paid_calls) SELECT uid,count(*) FROM fenced WHERE paid AND NOT byok GROUP BY uid
	ON CONFLICT(uid) DO UPDATE SET paid_calls=owner_usage.paid_calls+excluded.paid_calls`, uid, purgeStaging)
	if err == nil {
		// A failed chunk is never published. Drop any text it still holds,
		// including receipts fenced before the column was cleared above.
		_, err = tx.Exec(ctx, `UPDATE session_chunks SET result=NULL
			WHERE uid=$1 AND state='failed' AND result IS NOT NULL`, uid)
	}
	if err == nil && purgeStaging {
		// An expired reservation may already be failed and accounted for.
		// Schedule its cleanup without touching usage or an existing purge due time.
		_, err = tx.Exec(ctx, `UPDATE session_chunks
			SET staging_purge_at=COALESCE(staging_purge_if_refused_at,statement_timestamp()),
				staging_purge_if_refused_at=NULL
			WHERE uid=$1 AND state='failed' AND object_uri IS NOT NULL AND staging_purge_at IS NULL`, uid)
	}
	if err == nil && purgeStaging {
		// E2EE and sync-off forbid publishing text the session has not flushed.
		// Settlement stamps the result with the session revision, even for
		// the first chunk written before dirty_since. Keep flushed results
		// for rebuild and leave deletion-grace results available for restore.
		_, err = tx.Exec(ctx, `UPDATE session_chunks c SET result=NULL FROM sessions s
			WHERE c.uid=$1 AND s.uid=c.uid AND s.session_id=c.session_id AND c.state='complete'
			  AND c.result IS NOT NULL AND c.result_revision>s.flushed`, uid)
	}
	return err
}
