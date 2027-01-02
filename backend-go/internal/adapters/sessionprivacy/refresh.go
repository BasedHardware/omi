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

// refreshSlices spreads owners whose only remaining interest is stored transcripts or audio.
// Each pass reads one slice, so a lost notice is found within four hours.
const refreshSlices = 24

// copyWritten is the time a chunk's stored copy was written: its generation, in microseconds.
const copyWritten = `CASE WHEN c.object_generation>1000000000000000
	THEN to_timestamp(c.object_generation/1000000.0) ELSE c.received_at END`

// The bucket's age rule removes staged audio after at most 21 days, whatever
// object_uri still says. A lock keeps some copies for up to 60 days: those written
// between $2 and $3 (session.LockedUploads), also once a payment had them
// transcribed. Audio that expired while it waited for minutes is looked for as
// long. A copy replaced by a later upload is younger than received_at. A
// scheduled audio purge needs no further notice. Settled transcripts have no
// bucket expiry, so look for them independently of the audio and tenant row.
// Walk the leading uid key once per owner, skipping over all their chunks.
// Only the current slice needs a lookup of the actual payload columns.
const refreshOwnersSQL = `
		WITH RECURSIVE owners(uid) AS (
			(SELECT uid FROM session_chunks ORDER BY uid LIMIT 1)
			UNION ALL
			SELECT next_owner.uid FROM owners o CROSS JOIN LATERAL (
				SELECT uid FROM session_chunks WHERE uid>o.uid ORDER BY uid LIMIT 1
			) next_owner
		)
		SELECT uid FROM session_chunks WHERE state IN ('pending','reserved')
		UNION
		SELECT uid FROM session_chunks WHERE staging_purge_if_refused_at IS NOT NULL
		UNION
		SELECT uid FROM sessions WHERE deleted_at IS NULL AND
		  (dirty_since IS NOT NULL OR conversation_id IS NULL)
		UNION
		SELECT o.uid FROM owners o CROSS JOIN LATERAL (
		  SELECT FROM session_chunks c WHERE c.uid=o.uid AND (c.result IS NOT NULL OR (
		    c.object_uri IS NOT NULL AND c.staging_purge_at IS NULL
		    AND GREATEST(c.received_at,to_timestamp(c.object_generation/1000000.0))
		      >statement_timestamp()-CASE WHEN c.state='failed' OR (` + copyWritten + `>=$2 AND ` + copyWritten + `<$3)
		        THEN interval '62 days' ELSE interval '22 days' END)) LIMIT 1
		) retained WHERE mod(hashtext(o.uid)::bigint+2147483648, 24)=$1`

// Refresh reads one projection per owner with active work or deferred staging cleanup,
// and per owner of stored transcripts or retained audio in this interval's slice.
// The database gives one replica each interval even when several workerd pods are running.
// Intervals start on a fixed ten-minute grid, so a late pass cannot step over a slice.
func (s Store) Refresh(ctx context.Context, docs *docstore.Store) error {
	var interval int64
	err := s.pool.QueryRow(ctx, `UPDATE session_privacy_refresh
		SET due_at=to_timestamp((floor(extract(epoch FROM statement_timestamp())/600)+1)*600)
		WHERE singleton AND due_at<=statement_timestamp()
		RETURNING floor(extract(epoch FROM statement_timestamp())/600)::bigint`).Scan(&interval)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil
	}
	if err != nil {
		return err
	}
	return s.refreshSlice(ctx, docs, interval%refreshSlices)
}

func (s Store) refreshSlice(ctx context.Context, docs *docstore.Store, slice int64) error {
	rows, err := s.pool.Query(ctx, refreshOwnersSQL, slice, s.locked.From, s.locked.Until)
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

// readProjection returns the owner's current flags from the authority, or nil when it has none.
func readProjection(ctx context.Context, docs *docstore.Store, uid string) (map[string]any, error) {
	hash := sha256.Sum256([]byte(uid))
	key := hex.EncodeToString(hash[:])
	rows, err := docs.ScanCollection(ctx, docstore.GroupScan{
		Collection: privacyCollection, Limit: 1,
		Filters: []docstore.Filter{{Field: "go_owner_key", Operator: "==", Value: key}},
		Fields:  []string{"generation", "memo_token", "go_revision", "blocked", "purging", "go_user_refused", "go_sync_off", "go_deletion_refused", "go_deleting"},
	})
	if err != nil || len(rows) == 0 {
		return nil, err
	}
	fields := rows[0].Fields
	if _, ok := fields["go_revision"].(time.Time); !ok || rows[0].Path != privacyCollection+"/"+key {
		return nil, errors.New("invalid session privacy projection")
	}
	// Older projections may omit flags. A malformed flag must never be
	// interpreted as a restore and cancel a pending owner purge.
	for _, name := range []string{"blocked", "go_deleting", "purging", "go_user_refused", "go_sync_off", "go_deletion_refused"} {
		if value, present := fields[name]; present {
			if _, ok := value.(bool); !ok {
				return nil, errors.New("invalid session privacy flag")
			}
		}
	}
	return fields, nil
}

// OwnerPending reports that the authority holds no lasting refusal of an owner this store refuses:
// a protection cleanup is running, or this store's copy is behind. A missing or unreadable
// projection is not evidence of that. It reads only; the next notice or refresh moves the copy.
func OwnerPending(ctx context.Context, docs *docstore.Store, uid string) (bool, error) {
	ctx, cancel := context.WithTimeout(ctx, 3*time.Second)
	defer cancel()
	fields, err := readProjection(ctx, docs, uid)
	if err != nil || fields == nil {
		return false, err
	}
	return fields["blocked"] != true && fields["go_deleting"] != true &&
		fields["go_user_refused"] != true && fields["go_deletion_refused"] != true, nil
}

// owner names the account of one unfenced settings read. The caller's context bounds it.
type owner string

func (owner) Err() error       { return nil }
func (o owner) Tenant() string { return string(o) }

// protectionAllows reports whether the account itself still allows Go, whatever reason the
// projection holds. A Python server without go_sync_off moves an account to E2EE and leaves the
// old reason behind.
func protectionAllows(ctx context.Context, docs *docstore.Store, uid string) (bool, error) {
	// Less than the three seconds a refresh gives one owner, so a refusal can still be stored.
	ctx, cancel := context.WithTimeout(ctx, 2*time.Second)
	defer cancel()
	var user map[string]any
	found, err := docs.ReadTenantRoot(ctx, owner(uid), []string{"data_protection_level", "migration_status"}, &user)
	if err != nil || !found {
		return false, err
	}
	level, set := user["data_protection_level"]
	return user["migration_status"] == nil && (!set || level == "standard" || level == "enhanced"), nil
}

func (s Store) refreshOwner(ctx context.Context, docs *docstore.Store, uid string) error {
	fields, err := readProjection(ctx, docs, uid)
	if err != nil || fields == nil {
		return err
	}
	revision, ok := fields["go_revision"].(time.Time)
	if !ok {
		return errors.New("invalid session privacy projection")
	}
	deleting := fields["blocked"] == true || fields["go_deleting"] == true
	restorable := fields["purging"] == true || fields["go_deletion_refused"] == true
	policy := fields["go_user_refused"] == true
	// Cloud sync off alone refuses only new uploads. During a deletion grace period it must not
	// end work that a restore would resume.
	syncOff := policy && !deleting && fields["go_sync_off"] == true
	if syncOff {
		allows, err := protectionAllows(ctx, docs, uid)
		// A grace period or a cleanup refuses this owner whatever the account says, so it does not
		// wait for the account. A later refresh can still add the audio cleanup at this revision.
		if err != nil && !restorable {
			return err
		}
		syncOff = allows || err != nil
	}
	var generation int64
	if stored, ok := fields["generation"].(int64); ok {
		generation = stored
	}
	var token string
	if stored, ok := fields["memo_token"].(string); ok {
		token = stored
	}
	return s.Apply(ctx, Notice{
		UID: uid, Revision: revision, Generation: generation, MemoToken: token,
		Refused: deleting || restorable || policy && !syncOff, Deleting: deleting,
		PurgeStaging: policy && !deleting && (!syncOff || !restorable),
	})
}

// PublicationTarget identifies an owner and session eligible for publication.
type PublicationTarget struct{ UID, ID string }

// PublicationTargets skips refused owners before the limit is applied so
// their dirty sessions never displace other owners' work.
func (s Store) PublicationTargets(ctx context.Context, now time.Time, limit int) ([]PublicationTarget, error) {
	rows, err := s.pool.Query(ctx, `SELECT uid, session_id FROM session_publication_targets($1, $2)`, now, limit)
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
		  AND (p.conversation_id=s.conversation_id OR (s.conversation_id IS NULL AND
		    (p.conversation_id=s.session_id OR p.conversation_id=NULLIF(s.target_conversation_id,''))))
		  WHERE s.uid=$1 AND s.session_id=$2)`, uid, id).Scan(&refused)
	return refused, err
}
