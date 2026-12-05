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

// Store maintains session privacy projections and purge requests in Postgres.
type Store struct{ pool *pgxpool.Pool }

// New constructs a privacy store using the supplied pool.
func New(pool *pgxpool.Pool) Store { return Store{pool: pool} }

// Migrate installs the session privacy schema.
func (s Store) Migrate(ctx context.Context) error {
	return pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		if _, err := tx.Exec(ctx, "SELECT pg_advisory_xact_lock(1347375698, 2)"); err != nil {
			return err
		}
		_, err := tx.Exec(ctx, schema+refreshSchema+purgeSchema)
		return err
	})
}

// Ready checks that the session privacy schema is available.
func (s Store) Ready(ctx context.Context) error {
	_, err := s.pool.Exec(ctx, `SELECT FROM session_owner_privacy,session_privacy_refresh,session_privacy_purges LIMIT 0`)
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
		(!n.Deleting || n.Refused)
}

const applyNotice = `INSERT INTO session_owner_privacy(uid, revision, generation, memo_token, refused, deleting)
	VALUES ($1,$2,$3,$4,$5,$6)
	ON CONFLICT (uid) DO UPDATE SET revision=excluded.revision, generation=excluded.generation,
		memo_token=excluded.memo_token, refused=excluded.refused, deleting=excluded.deleting
	WHERE session_owner_privacy.revision < excluded.revision`

// Apply ignores retries and stale pushes, including a refresh racing a newer push.
func (s Store) Apply(ctx context.Context, notice Notice) error {
	if !notice.Valid() {
		return errors.New("invalid owner privacy notice")
	}
	return pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		if _, err := tx.Exec(ctx, "SELECT pg_advisory_xact_lock("+ownerLockKey+")", notice.UID); err != nil {
			return err
		}
		result, err := tx.Exec(ctx, applyNotice, notice.UID, notice.Revision, notice.Generation,
			notice.MemoToken, notice.Refused, notice.Deleting)
		if err != nil || result.RowsAffected() == 0 {
			return err
		}
		if notice.Refused {
			if fenceErr := fenceReservations(ctx, tx, notice.UID); fenceErr != nil {
				return fenceErr
			}
		}
		if notice.Deleting {
			_, err = tx.Exec(ctx, enqueuePurge, notice.UID, "")
		} else {
			_, err = tx.Exec(ctx, "DELETE FROM session_privacy_purges WHERE uid=$1 AND conversation_id=''", notice.UID)
		}
		return err
	})
}

func fenceReservations(ctx context.Context, tx pgx.Tx, uid string) error {
	// Revoke unpaid leases so they can resume if the owner becomes eligible
	// again. An authorized call may have crossed the paid boundary already.
	_, err := tx.Exec(ctx, `WITH fenced AS (
		UPDATE session_chunks SET
			state=CASE WHEN authorized_at IS NULL THEN 'pending' ELSE 'failed' END,
			lease_until=NULL,paid=(authorized_at IS NOT NULL),
			settled_at=CASE WHEN authorized_at IS NOT NULL THEN statement_timestamp() END,
			reservation=CASE WHEN authorized_at IS NOT NULL THEN reservation END,
			reserved_at=CASE WHEN authorized_at IS NOT NULL THEN reserved_at END
		WHERE uid=$1 AND state='reserved' RETURNING uid,paid
	)
	INSERT INTO owner_usage(uid,paid_calls) SELECT uid,count(*) FROM fenced WHERE paid GROUP BY uid
	ON CONFLICT(uid) DO UPDATE SET paid_calls=owner_usage.paid_calls+excluded.paid_calls`, uid)
	return err
}
