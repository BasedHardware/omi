package sessionprivacy

import (
	"context"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

// PendingAges separates deletion requests from what a refusal leaves to clean up.
type PendingAges struct {
	Account, Conversation, Staging, Text, Hidden, HiddenTerm time.Duration
}

// Oldest is the age behind the existing alert gauge.
func (a PendingAges) Oldest() time.Duration {
	return max(a.Account, a.Conversation, a.Staging, a.Text, a.Hidden, a.HiddenTerm)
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
		case "hidden":
			ages.Hidden = max(ages.Hidden, group.Oldest)
		case "hidden_term":
			ages.HiddenTerm = max(ages.HiddenTerm, group.Oldest)
		}
	}
	return ages
}

// Waiting counts one kind of unfinished cleanup that waits for one reason.
type Waiting struct {
	Kind   string
	Reason WaitReason
	Rows   int64
	Oldest time.Duration
}

// backlogSQL reads all kinds in one statement. The two parts of hidden words are empty before their tables are there.
func backlogSQL(hiddenSound, hiddenWords string) string {
	return `SELECT CASE WHEN conversation_id='' THEN 'account' ELSE 'conversation' END,COALESCE(wait_reason,'pending'),count(*),
		GREATEST(0,extract(epoch FROM statement_timestamp()-min(enqueued_at)))::float8
		FROM session_privacy_purges WHERE finished_at IS NULL GROUP BY 1,2
	UNION ALL
	SELECT 'staging',COALESCE(reason,'pending'),count(*),GREATEST(0,extract(epoch FROM statement_timestamp()-min(since)))::float8 FROM (
		SELECT staging_wait_reason AS reason,COALESCE(staging_wait_since,staging_purge_at) AS since FROM session_chunks WHERE staging_purge_at IS NOT NULL
		` + hiddenSound + `
	) staging GROUP BY 2
	UNION ALL
	SELECT 'upload_part',wait_reason,count(*),GREATEST(0,extract(epoch FROM statement_timestamp()-min(created_at)))::float8
		FROM session_external_parts WHERE wait_reason IS NOT NULL GROUP BY 2
	UNION ALL
	SELECT 'text',COALESCE(withheld_wait_reason,'pending'),count(*),
		GREATEST(0,extract(epoch FROM statement_timestamp()-min(withheld_since)))::float8
		FROM session_owner_privacy WHERE withheld_text IS NOT NULL GROUP BY 2
	` + hiddenWords
}

const (
	// Every term is over 26 days after its words were hidden (sessionstore), and 30 days are promised. Words that are
	// still here a day later are late, with three days left. The reason to wait is asked for every day: one that is older
	// than that says nothing about now.
	hiddenTermLate     = "27 days"
	hiddenSoundBacklog = `UNION ALL
		SELECT h.sound_wait_reason,p.revision FROM hidden_speech h JOIN session_owner_privacy p USING (uid) WHERE ` + refusedSound
	hiddenWordsBacklog = `UNION ALL
	SELECT 'hidden',COALESCE(erase_wait_reason,'pending'),count(*),
		GREATEST(0,extract(epoch FROM statement_timestamp()-min(erase_asked_at)))::float8
		FROM hidden_speech WHERE erase_asked_at IS NOT NULL GROUP BY 2
	UNION ALL
	SELECT 'hidden_term',CASE WHEN hidden_until<statement_timestamp()-interval '2 days' THEN 'pending' ELSE COALESCE(erase_wait_reason,'pending') END,count(*),
		GREATEST(0,extract(epoch FROM statement_timestamp()-min(hidden_at)-interval '` + hiddenTermLate + `'))::float8
		FROM hidden_speech WHERE erase_asked_at IS NULL AND hidden_at<=statement_timestamp()-interval '` + hiddenTermLate + `' GROUP BY 2`
)

// Backlog groups unfinished cleanup by kind and reason, without any identity. Upload parts count
// only once a cleanup has had to wait.
func (s Store) Backlog(ctx context.Context) ([]Waiting, error) {
	there, err := pg.HiddenSpeech(ctx, s.pool)
	if err != nil {
		return nil, err
	}
	sql := backlogSQL("", "")
	if there {
		sql = backlogSQL(hiddenSoundBacklog, hiddenWordsBacklog)
	}
	rows, err := s.pool.Query(ctx, sql)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, func(row pgx.CollectableRow) (Waiting, error) {
		var group Waiting
		var seconds float64
		scanErr := row.Scan(&group.Kind, &group.Reason, &group.Rows, &seconds)
		group.Oldest = time.Duration(seconds * float64(time.Second))
		return group, scanErr
	})
}
