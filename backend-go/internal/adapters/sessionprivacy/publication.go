package sessionprivacy

import (
	"cmp"
	"context"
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
	// Retrying marks a prior flush attempt with at least 15 minutes of dirty time, regardless of delivery lag.
	Retrying bool
}

// PublicationCursor walks the full key space, unsummarized sessions and
// dirty sessions independently. No position acknowledges work.
type PublicationCursor struct {
	PublicationTarget
	AfterIntake, ThroughIntake time.Time
	AfterDirty, ThroughDirty   time.Time
	AfterResult                *time.Time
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

const publicationFields = `uid,session_id,conversation_id,deleted_at,empty_at,revision,dirty_since,
	last_result_at,last_chunk_at,capture_end_s,finish,first_flush_started_at`

const dirtySessions = `SELECT ` + publicationFields + ` FROM sessions
	WHERE deleted_at IS NULL AND dirty_since IS NOT NULL AND dirty_since<=$8`

// Walk unsummarized sessions by intake independently of the newest intake
// and oldest dirty windows. This includes drained placeholders that have no
// dirty clock, without scanning the summarized archive. The primary-key walk
// covers exact timestamp ties, including NULL last_result_at. Stay in
// session_flush_due order: sorting by session key here could read an entire
// group of tied rows. Advance even when every candidate was refused.
const publicationPageSQL = `WITH walk AS MATERIALIZED (
	SELECT ` + publicationFields + ` FROM sessions
	WHERE (uid,session_id)>($2,$3) ORDER BY uid,session_id LIMIT 128
), idle AS MATERIALIZED (
	SELECT ` + publicationFields + ` FROM sessions
	WHERE deleted_at IS NULL AND summary_at IS NULL AND last_chunk_at>$4 AND last_chunk_at<=$5
	ORDER BY last_chunk_at LIMIT 128
), dirty AS MATERIALIZED (
	-- Exactly one seek runs. A NULL result is last in its timestamp group.
	(` + dirtySessions + ` AND $7::timestamptz IS NULL AND dirty_since>$6
		ORDER BY dirty_since,last_result_at LIMIT 128)
	UNION ALL
	(` + dirtySessions + ` AND $7 IS NOT NULL AND (dirty_since,last_result_at)>($6,$7)
		ORDER BY dirty_since,last_result_at LIMIT 128)
), candidates AS MATERIALIZED (
	SELECT ` + publicationFields + ` FROM walk
	UNION SELECT ` + publicationFields + ` FROM idle
	UNION (SELECT ` + publicationFields + ` FROM sessions WHERE deleted_at IS NULL AND summary_at IS NULL
		ORDER BY last_chunk_at DESC LIMIT 128)
	UNION SELECT ` + publicationFields + ` FROM dirty
), eligible AS (
	SELECT s.uid,s.session_id,EXTRACT(EPOCH FROM s.last_chunk_at)-s.capture_end_s BETWEEN 0 AND 600 AS fresh,
		COALESCE(s.dirty_since,s.last_chunk_at) AS since,s.revision,
		s.first_flush_started_at IS NOT NULL AND s.dirty_since IS NOT NULL
			AND s.dirty_since <= as_of - interval '15 minutes' AS retrying
	FROM candidates s JOIN queue_tenants q ON q.uid=s.uid COLLATE "default" CROSS JOIN (SELECT $1::timestamptz AS as_of) t
	` + publicationEligibility + `
)
SELECT uid,session_id,fresh,since,revision,retrying,'',NULL::timestamptz FROM eligible
UNION ALL (SELECT uid,session_id,false,$1::timestamptz,0,false,'walk',NULL FROM walk ORDER BY uid DESC,session_id DESC LIMIT 1)
UNION ALL (SELECT '','',false,last_chunk_at,0,false,'idle',NULL FROM idle ORDER BY last_chunk_at DESC LIMIT 1)
-- A short dirty page wraps immediately, keeping small backlogs visible on every pass.
UNION ALL (SELECT uid,session_id,false,dirty_since,0,false,'dirty',last_result_at FROM dirty ORDER BY dirty_since,last_result_at OFFSET 127)`

// Freeze each sweep so sustained intake cannot keep extending the tail.
func (c PublicationCursor) args(now time.Time) []any {
	return []any{now, c.UID, c.ID, c.AfterIntake, cmp.Or(c.ThroughIntake, now),
		c.AfterDirty, c.AfterResult, cmp.Or(c.ThroughDirty, now)}
}

// PublicationPage returns a bounded eligible set and the next positions.
// Exhausted walks wrap independently.
func (s Store) PublicationPage(ctx context.Context, now time.Time, after PublicationCursor) ([]PublicationCandidate, PublicationCursor, error) {
	rows, err := s.pool.Query(ctx, publicationPageSQL, after.args(now)...)
	if err != nil {
		return nil, PublicationCursor{}, err
	}
	var next PublicationCursor
	var page []PublicationCandidate
	var row PublicationCandidate
	var cursor string
	var result *time.Time
	_, err = pgx.ForEachRow(rows, []any{&row.UID, &row.ID, &row.Fresh, &row.Since, &row.Revision, &row.Retrying, &cursor, &result}, func() error {
		switch cursor {
		case "walk":
			next.PublicationTarget = row.PublicationTarget
		case "idle":
			next.AfterIntake, next.ThroughIntake = row.Since, cmp.Or(after.ThroughIntake, now)
		case "dirty":
			next.AfterDirty, next.ThroughDirty, next.AfterResult = row.Since, cmp.Or(after.ThroughDirty, now), result
		default:
			page = append(page, row)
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
