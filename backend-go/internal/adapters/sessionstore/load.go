package sessionstore

import (
	"context"
	"time"
)

// StatementTime is how long statements have run on this database server since its statistics were last reset, in every
// database and for every login. It needs no extra right, while pg_stat_activity hides other logins' statements.
//
// A statement counts, waits included, after its transaction has ended and its connection has run another one that reads
// a table. The helper processes of a parallel query and the database's background work are not in it.
func (s *Store) StatementTime(ctx context.Context) (time.Duration, error) {
	var ms float64
	err := s.pool.QueryRow(ctx, "SELECT sum(active_time) FROM pg_stat_database").Scan(&ms)
	return time.Duration(ms * float64(time.Millisecond)), err
}
