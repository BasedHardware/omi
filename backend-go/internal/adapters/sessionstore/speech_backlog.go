package sessionstore

import "context"

// The worker resolves at most ten owners per pass. This sample counts all
// eligible chunks at a single database timestamp, independent of that cursor.
const speechBacklogSQL = `SELECT count(*),
 COALESCE(EXTRACT(EPOCH FROM statement_timestamp()-min(settled_at)),0)::float8
 FROM session_chunks
 WHERE state='complete' AND metadata ? 'speech_due'
 AND settled_at<=statement_timestamp()-interval '2 hours'`

// SpeechBacklog returns the row count and age since settlement in seconds.
func (s *Store) SpeechBacklog(ctx context.Context) (int64, float64, error) {
	var count int64
	var oldest float64
	err := s.pool.QueryRow(ctx, speechBacklogSQL).Scan(&count, &oldest)
	return count, oldest, err
}
