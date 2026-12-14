package sessionprivacy

import (
	"context"
	"time"

	"github.com/jackc/pgx/v5"
)

// PublicationCandidate carries scheduling evidence only. The publisher rechecks
// privacy and locks the session revision before writing a conversation.
type PublicationCandidate struct {
	PublicationTarget
	Fresh bool
	Since time.Time
}

// Keep the eligibility predicate identical to the replay function in 006_publication.sql.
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
	last_result_at,last_chunk_at,capture_end_s,finish`

// The two hot windows use session_idle and session_flush_due. The primary-key
// walk is independent of traffic and reaches even a drained, initialized
// placeholder with no dirty clock. Return the cursor even on an all-refused page.
const publicationPageSQL = `WITH walk AS MATERIALIZED (
	SELECT ` + publicationFields + ` FROM sessions
	WHERE (uid,session_id)>($2,$3) ORDER BY uid,session_id LIMIT 128
), candidates AS MATERIALIZED (
	SELECT ` + publicationFields + ` FROM walk
	UNION (SELECT ` + publicationFields + ` FROM sessions WHERE deleted_at IS NULL AND summary_at IS NULL
		ORDER BY last_chunk_at DESC LIMIT 128)
	UNION (SELECT ` + publicationFields + ` FROM sessions WHERE deleted_at IS NULL AND dirty_since IS NOT NULL
		ORDER BY dirty_since,last_result_at LIMIT 128)
), eligible AS (
	SELECT s.uid,s.session_id,EXTRACT(EPOCH FROM s.last_chunk_at)-s.capture_end_s BETWEEN 0 AND 600 AS fresh,
		COALESCE(s.dirty_since,s.last_chunk_at) AS since
	FROM candidates s JOIN queue_tenants q ON q.uid=s.uid CROSS JOIN (SELECT $1::timestamptz AS as_of) t
	` + publicationEligibility + `
)
SELECT uid,session_id,fresh,since,false FROM eligible
UNION ALL (SELECT uid,session_id,false,$1::timestamptz,true FROM walk ORDER BY uid DESC,session_id DESC LIMIT 1)`

// PublicationPage returns a bounded eligible set and the next primary-key cursor.
// An empty cursor wraps. The cursor conveys no ownership or publication authority.
func (s Store) PublicationPage(ctx context.Context, now time.Time, after PublicationTarget) ([]PublicationCandidate, PublicationTarget, error) {
	rows, err := s.pool.Query(ctx, publicationPageSQL, now, after.UID, after.ID)
	if err != nil {
		return nil, PublicationTarget{}, err
	}
	var next PublicationTarget
	var page []PublicationCandidate
	var row PublicationCandidate
	var cursor bool
	_, err = pgx.ForEachRow(rows, []any{&row.UID, &row.ID, &row.Fresh, &row.Since, &cursor}, func() error {
		if cursor {
			next = row.PublicationTarget
		} else {
			page = append(page, row)
		}
		return nil
	})
	return page, next, err
}
