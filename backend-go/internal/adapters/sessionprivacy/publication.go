package sessionprivacy

import (
	"cmp"
	"context"
	"errors"
	"slices"
	"time"

	"github.com/jackc/pgx/v5"
)

// PublicationCandidate carries scheduling evidence only. The publisher rechecks
// privacy and locks the session revision before writing a conversation.
type PublicationCandidate struct {
	PublicationTarget
	Fresh bool
	Walk  bool
	Since time.Time
	// Revision is the session's text revision when it was selected.
	Revision int64
}

// PublicationCursor advances through the full key space and the smaller
// unsummarized population independently. Neither position acknowledges work.
type PublicationCursor struct {
	PublicationTarget
	AfterIntake, ThroughIntake time.Time
}

// Keep the eligibility predicate identical to the replay function in 007_publication_parked.sql.
// The worker needs its LIMIT before the eligibility probes, not a sort over every due row.
const publicationEligibility = `WHERE s.deleted_at IS NULL AND s.empty_at IS NULL
      AND NOT EXISTS (SELECT FROM session_owner_privacy p WHERE p.uid = s.uid AND p.refused)
      AND NOT EXISTS (
          SELECT FROM session_privacy_purges p WHERE p.uid = s.uid AND p.conversation_id <> ''
            AND p.conversation_id = COALESCE(s.conversation_id, s.session_id))
      AND (
          -- Initialize only when results or eligible compute exist.
          (s.conversation_id IS NULL AND (s.revision > 0 OR EXISTS (
              SELECT FROM session_chunks c WHERE c.uid = s.uid AND c.session_id = s.session_id
                AND c.state IN ('pending','reserved')
                -- A parked chunk cannot be claimed until released, so it opens no placeholder.
                AND c.ready_at < 'infinity' AND c.allowance_deadline IS NULL
                AND (c.route <> 'gpu' OR q.entitlement_check_at IS NULL OR c.metadata->>'funding' = 'byok'))))
          OR (s.dirty_since IS NOT NULL AND
              (s.last_result_at <= as_of - interval '10 seconds' OR s.dirty_since <= as_of - interval '60 seconds'))
          -- Drain retires even an initialized placeholder, and expedites finished recordings.
          OR ((s.revision = 0 OR (s.dirty_since IS NOT NULL AND s.finish IS NOT NULL))
              AND NOT EXISTS (
                  SELECT FROM session_chunks c WHERE c.uid = s.uid AND c.session_id = s.session_id
                    AND c.state IN ('pending','reserved')))
      )`

// The oldest session owed work, in the order of session_publication_targets. The function is not used
// here: its join of queue_tenants and its missing index condition make one row cost a read and a sort
// of every waiting session. This read stops at the first owed session, but passes every older one that
// only waits for allowance.
const oldestOwedSQL = `SELECT extract(epoch FROM t.as_of-COALESCE(s.last_result_at,s.last_chunk_at))::float8
	FROM sessions s JOIN queue_tenants q ON q.uid=s.uid COLLATE "default" CROSS JOIN (SELECT $1::timestamptz AS as_of) t
	` + publicationEligibility + `
	AND (s.conversation_id IS NULL OR s.dirty_since IS NOT NULL OR s.revision=0)
	ORDER BY COALESCE(s.last_result_at,s.last_chunk_at),s.uid,s.session_id LIMIT 1`

// OldestOwedAge is the age in seconds of the oldest session the publisher owes work, from its last
// result or chunk. Zero means nothing is owed. It can read every session that waits for allowance, so
// call it every few minutes at most.
func (s Store) OldestOwedAge(ctx context.Context, now time.Time) (float64, error) {
	var age float64
	err := s.pool.QueryRow(ctx, oldestOwedSQL, now).Scan(&age)
	if errors.Is(err, pgx.ErrNoRows) {
		return 0, nil
	}
	return max(age, 0), err
}

const publicationFields = `uid,session_id,conversation_id,deleted_at,empty_at,revision,dirty_since,
	last_result_at,last_chunk_at,capture_end_s,finish`

// Walk unsummarized sessions by intake independently of the newest intake
// and oldest dirty windows. This includes drained placeholders that have no
// dirty clock, without scanning the summarized archive. The primary-key walk
// also catches tied intake timestamps and late work on a summarized session.
// Advance both cursors even when every candidate was refused.
const publicationPageSQL = `WITH walk AS MATERIALIZED (
	SELECT ` + publicationFields + ` FROM sessions
	WHERE (uid,session_id)>($2,$3) ORDER BY uid,session_id LIMIT 128
), idle AS MATERIALIZED (
	SELECT ` + publicationFields + ` FROM sessions
	WHERE deleted_at IS NULL AND summary_at IS NULL AND last_chunk_at>$4 AND last_chunk_at<=$5
	ORDER BY last_chunk_at LIMIT 128
), candidates AS MATERIALIZED (
	SELECT ` + publicationFields + ` FROM walk
	UNION SELECT ` + publicationFields + ` FROM idle
	UNION (SELECT ` + publicationFields + ` FROM sessions WHERE deleted_at IS NULL AND summary_at IS NULL
		ORDER BY last_chunk_at DESC LIMIT 128)
	UNION (SELECT ` + publicationFields + ` FROM sessions WHERE deleted_at IS NULL AND dirty_since IS NOT NULL
		ORDER BY dirty_since,last_result_at LIMIT 128)
), eligible AS (
	SELECT s.uid,s.session_id,EXTRACT(EPOCH FROM s.last_chunk_at)-s.capture_end_s BETWEEN 0 AND 600 AS fresh,
		COALESCE(s.dirty_since,s.last_chunk_at) AS since,s.revision
	FROM candidates s JOIN queue_tenants q ON q.uid=s.uid COLLATE "default" CROSS JOIN (SELECT $1::timestamptz AS as_of) t
	` + publicationEligibility + `
)
SELECT uid,session_id,fresh,since,revision,false FROM eligible
UNION ALL (SELECT uid,session_id,false,$1::timestamptz,0,true FROM walk ORDER BY uid DESC,session_id DESC LIMIT 1)
UNION ALL (SELECT '','',false,last_chunk_at,0,true FROM idle ORDER BY last_chunk_at DESC LIMIT 1)`

// PublicationPage returns a bounded eligible set and both next positions.
// Exhausted walks wrap independently.
func (s Store) PublicationPage(ctx context.Context, now time.Time, after PublicationCursor) ([]PublicationCandidate, PublicationCursor, error) {
	// Freeze each sweep. Otherwise sustained intake can keep extending the
	// tail after an earlier session becomes drained without a new timestamp.
	through := after.ThroughIntake
	if through.IsZero() {
		through = now
	}
	rows, err := s.pool.Query(ctx, publicationPageSQL, now, after.UID, after.ID, after.AfterIntake, through)
	if err != nil {
		return nil, PublicationCursor{}, err
	}
	var next PublicationCursor
	var page []PublicationCandidate
	var row PublicationCandidate
	var cursor bool
	_, err = pgx.ForEachRow(rows, []any{&row.UID, &row.ID, &row.Fresh, &row.Since, &row.Revision, &cursor}, func() error {
		switch {
		case !cursor:
			page = append(page, row)
		case row.UID == "":
			next.AfterIntake, next.ThroughIntake = row.Since, through
		default:
			next.PublicationTarget = row.PublicationTarget
		}
		return nil
	})
	// Return walk rows in key order so the caller can keep unattempted overflow.
	slices.SortFunc(page, func(a, b PublicationCandidate) int { return keyOrder(a.PublicationTarget, b.PublicationTarget) })
	for i, row := range page {
		page[i].Walk = keyOrder(row.PublicationTarget, after.PublicationTarget) > 0 && keyOrder(row.PublicationTarget, next.PublicationTarget) <= 0
	}
	return page, next, err
}

func keyOrder(a, b PublicationTarget) int {
	return cmp.Or(cmp.Compare(a.UID, b.UID), cmp.Compare(a.ID, b.ID))
}
