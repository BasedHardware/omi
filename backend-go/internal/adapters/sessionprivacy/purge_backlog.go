package sessionprivacy

import (
	"context"
	"time"

	"github.com/jackc/pgx/v5"
)

// PendingAges separates deletion requests from what a refusal leaves to clean up.
type PendingAges struct {
	Account, Conversation, Staging, Text time.Duration
}

// Oldest is the age behind the existing alert gauge.
func (a PendingAges) Oldest() time.Duration {
	return max(a.Account, a.Conversation, a.Staging, a.Text)
}

// OldestPendingAge reports the age of the oldest unfinished purge of any kind.
func (s Store) OldestPendingAge(ctx context.Context) (time.Duration, error) {
	ages, err := s.OldestPendingAges(ctx)
	return ages.Oldest(), err
}

// OldestPendingAges keeps the original age clocks and reads all kinds at one snapshot. A legal hold
// or an account deletion that is not final is a correct wait, so it has no pending age.
func (s Store) OldestPendingAges(ctx context.Context) (PendingAges, error) {
	backlog, err := s.Backlog(ctx)
	return AgesOf(backlog), err
}

// AgesOf keeps the oldest age of each kind that is late for a reason other than a correct wait.
func AgesOf(backlog []Waiting) PendingAges {
	var ages PendingAges
	for _, group := range backlog {
		if group.Reason.Expected() {
			continue
		}
		switch group.Kind {
		case "account":
			ages.Account = max(ages.Account, group.Oldest)
		case "conversation":
			ages.Conversation = max(ages.Conversation, group.Oldest)
		case "staging":
			ages.Staging = max(ages.Staging, group.Oldest)
		case "text":
			ages.Text = max(ages.Text, group.Oldest)
		}
	}
	return ages
}

// Waiting counts one kind of unfinished cleanup that waits for one reason.
type Waiting struct {
	Kind           string
	Reason         WaitReason
	Rows           int64
	Oldest         time.Duration
	MissingResults int64
}

// Include provisional sessions fenced by matchesPurge before publication bound the card.
const missingResultsSQL = `SELECT count(*) FROM sessions s JOIN session_chunks c USING(uid,session_id)
 WHERE s.uid=p.uid AND c.result IS NOT NULL AND (s.conversation_id=p.conversation_id OR
 (s.conversation_id IS NULL AND (s.session_id=p.conversation_id OR s.target_conversation_id=p.conversation_id)))`

const backlogSQL = `SELECT CASE WHEN conversation_id='' THEN 'account' ELSE 'conversation' END,COALESCE(wait_reason,'pending'),count(*),
		GREATEST(0,extract(epoch FROM statement_timestamp()-min(enqueued_at)))::float8,
  COALESCE(sum(CASE WHEN p.inferred AND p.wait_reason='missing' AND p.enqueued_at < statement_timestamp()-interval '7 days'
    THEN (` + missingResultsSQL + `) END),0)::bigint
		FROM session_privacy_purges p WHERE finished_at IS NULL GROUP BY 1,2
	UNION ALL
	SELECT 'staging',COALESCE(staging_wait_reason,'pending'),count(*),
		GREATEST(0,extract(epoch FROM statement_timestamp()-min(COALESCE(staging_wait_since,staging_purge_at))))::float8,0
		FROM session_chunks WHERE staging_purge_at IS NOT NULL GROUP BY 2
	UNION ALL
	SELECT 'upload_part',wait_reason,count(*),GREATEST(0,extract(epoch FROM statement_timestamp()-min(created_at)))::float8,0
		FROM session_external_parts WHERE wait_reason IS NOT NULL GROUP BY 2
	UNION ALL
	SELECT 'text',COALESCE(withheld_wait_reason,'pending'),count(*),
		GREATEST(0,extract(epoch FROM statement_timestamp()-min(withheld_since)))::float8,0
		FROM session_owner_privacy WHERE withheld_text IS NOT NULL GROUP BY 2`

// Backlog groups unfinished cleanup by kind and reason, without any identity. Upload parts count
// only once a cleanup has had to wait.
func (s Store) Backlog(ctx context.Context) ([]Waiting, error) {
	rows, err := s.pool.Query(ctx, backlogSQL)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, func(row pgx.CollectableRow) (Waiting, error) {
		var group Waiting
		var seconds float64
		scanErr := row.Scan(&group.Kind, &group.Reason, &group.Rows, &seconds, &group.MissingResults)
		group.Oldest = time.Duration(seconds * float64(time.Second))
		return group, scanErr
	})
}
