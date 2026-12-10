package sessionprivacy

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
	"golang.org/x/sync/errgroup"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const privacyCollection = "batch_pipeline_privacy"

// Refresh reads one projection per owner with active work or deferred staging cleanup.
// The database gives one replica each interval even when several workerd pods are running.
func (s Store) Refresh(ctx context.Context, docs *docstore.Store) error {
	var claimed bool
	err := s.pool.QueryRow(ctx, `WITH claim AS (
		UPDATE session_privacy_refresh SET due_at=clock_timestamp()+interval '10 minutes'
		WHERE singleton AND due_at<=clock_timestamp() RETURNING 1
	) SELECT EXISTS (SELECT FROM claim)`).Scan(&claimed)
	if err != nil || !claimed {
		return err
	}
	rows, err := s.pool.Query(ctx, `
		SELECT DISTINCT uid FROM session_chunks WHERE state IN ('pending','reserved')
		UNION
		SELECT uid FROM session_chunks WHERE staging_purge_if_refused_at IS NOT NULL
		UNION
		SELECT uid FROM sessions WHERE deleted_at IS NULL AND
		  (dirty_since IS NOT NULL OR conversation_id IS NULL)`)
	if err != nil {
		return err
	}
	owners, err := pgx.CollectRows(rows, pgx.RowTo[string])
	if err != nil {
		return err
	}
	var group errgroup.Group
	group.SetLimit(8)
	for _, uid := range owners {
		if ctx.Err() != nil {
			break
		}
		group.Go(func() error {
			call, cancel := context.WithTimeout(ctx, 3*time.Second)
			defer cancel()
			return s.refreshOwner(call, docs, uid)
		})
	}
	if err := group.Wait(); err != nil {
		return errors.New("session privacy refresh failed for one or more owners")
	}
	return ctx.Err()
}

func (s Store) refreshOwner(ctx context.Context, docs *docstore.Store, uid string) error {
	hash := sha256.Sum256([]byte(uid))
	key := hex.EncodeToString(hash[:])
	rows, err := docs.ScanCollection(ctx, docstore.GroupScan{
		Collection: privacyCollection, Limit: 1,
		Filters: []docstore.Filter{{Field: "go_owner_key", Operator: "==", Value: key}},
		Fields:  []string{"generation", "memo_token", "go_revision", "blocked", "purging", "go_user_refused", "go_deletion_refused", "go_deleting"},
	})
	if err != nil || len(rows) == 0 {
		return err
	}
	row := rows[0]
	revision, ok := row.Fields["go_revision"].(time.Time)
	if !ok || row.Path != privacyCollection+"/"+key {
		return errors.New("invalid session privacy projection")
	}
	fields := row.Fields
	deleting := fields["blocked"] == true || fields["go_deleting"] == true
	refused := deleting || fields["purging"] == true || fields["go_user_refused"] == true || fields["go_deletion_refused"] == true
	var generation int64
	if stored, ok := fields["generation"].(int64); ok {
		generation = stored
	}
	var token string
	if stored, ok := fields["memo_token"].(string); ok {
		token = stored
	}
	return s.Apply(ctx, Notice{
		UID: uid, Revision: revision, Generation: generation, MemoToken: token, Refused: refused, Deleting: deleting,
		PurgeStaging: !deleting && fields["go_user_refused"] == true,
	})
}

// PublicationTarget identifies an owner and session eligible for publication.
type PublicationTarget struct{ UID, ID string }

// PublicationTargets skips refused owners before the limit is applied so
// their dirty sessions never displace other owners' work.
func (s Store) PublicationTargets(ctx context.Context, now time.Time, limit int) ([]PublicationTarget, error) {
	rows, err := s.pool.Query(ctx, `SELECT s.uid,s.session_id FROM sessions s
		WHERE s.deleted_at IS NULL AND (s.conversation_id IS NULL OR s.dirty_since IS NOT NULL AND
		  (s.last_result_at <= $1::timestamptz-interval '10 seconds' OR s.dirty_since <= $1::timestamptz-interval '60 seconds'
		   OR (s.finish IS NOT NULL AND NOT EXISTS (SELECT 1 FROM session_chunks c WHERE c.uid=s.uid AND c.session_id=s.session_id AND c.state IN ('pending','reserved')))))
		AND NOT EXISTS (SELECT FROM session_owner_privacy p WHERE p.uid=s.uid AND p.refused)
		AND NOT EXISTS (SELECT FROM session_privacy_purges p WHERE p.uid=s.uid AND p.conversation_id<>''
		  AND (p.conversation_id=s.conversation_id OR (s.conversation_id IS NULL AND p.conversation_id=s.session_id)))
		ORDER BY COALESCE(s.last_result_at,s.last_chunk_at),s.uid,s.session_id LIMIT $2`, now, limit)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, pgx.RowToStructByPos[PublicationTarget])
}

// PublicationRefused rechecks a candidate after it enters its publication scope.
func (s Store) PublicationRefused(ctx context.Context, uid, id string) (bool, error) {
	var refused bool
	err := s.pool.QueryRow(ctx, `SELECT EXISTS (SELECT FROM session_owner_privacy WHERE uid=$1 AND refused)
		OR EXISTS (SELECT FROM sessions s JOIN session_privacy_purges p ON p.uid=s.uid
		  AND (p.conversation_id=s.conversation_id OR (s.conversation_id IS NULL AND p.conversation_id=s.session_id))
		  WHERE s.uid=$1 AND s.session_id=$2)`, uid, id).Scan(&refused)
	return refused, err
}
