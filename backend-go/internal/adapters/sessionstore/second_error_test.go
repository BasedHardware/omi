package sessionstore

import (
	"errors"
	"strings"
	"testing"

	"github.com/jackc/pgx/v5"
)

// Two leaders see enough space for one more piece. Neither an abort nor a
// restart can let both spend those seconds.
func TestSecondErrorConcurrentBudget(t *testing.T) {
	t.Parallel()
	s, _ := testStore(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, `INSERT INTO session_second_error_budget
 SELECT now(),7199 FROM generate_series(1,5)`); err != nil {
		t.Fatal(err)
	}
	reserve := func(tx pgx.Tx) error { return reserveFinal(ctx, tx, 5) }
	if err := pgx.BeginFunc(ctx, s.pool, func(tx pgx.Tx) error {
		if err := reserve(tx); err != nil {
			return err
		}
		return errNoReopen
	}); !errors.Is(err, errNoReopen) {
		t.Fatal(err)
	}
	results := make(chan error, 2)
	for range 2 {
		go func() { results <- pgx.BeginFunc(ctx, s.pool, reserve) }()
	}
	var committed, refused int
	for range 2 {
		switch err := <-results; {
		case err == nil:
			committed++
		case errors.Is(err, errNoReopen):
			refused++
		default:
			t.Fatal(err)
		}
	}
	if committed != 1 || refused != 1 {
		t.Fatalf("committed %d, refused %d", committed, refused)
	}
}

func TestSecondErrorMigrationOnPopulatedTable(t *testing.T) {
	t.Parallel()
	s, _ := testStore(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, `DELETE FROM schema_sessionstore WHERE name='024_second_error.sql';
 DROP INDEX session_second_error_due;
 DROP TABLE session_second_error_budget;
 INSERT INTO queue_tenants(uid) VALUES ('owner');
 INSERT INTO session_chunks(uid,chunk_key,capture_start_s,capture_end_s,state)
 VALUES ('owner','piece',1,2,'silent')`); err != nil {
		t.Fatal(err)
	}
	if err := s.Migrate(ctx); err == nil || !strings.Contains(err.Error(), "build session_second_error_due concurrently") {
		t.Fatalf("expected prebuild requirement, got %v", err)
	}
	// Execute the operator command verbatim, on its own connection outside Migrate.
	raw, err := migrations.ReadFile("migrations/024_second_error.sql")
	if err != nil {
		t.Fatal(err)
	}
	lines := strings.Split(string(raw), "\n")
	build := strings.TrimPrefix(lines[1], "-- ") + " " + strings.TrimPrefix(lines[2], "-- ")
	if _, err := s.pool.Exec(ctx, build); err != nil {
		t.Fatal(err)
	}
	if err := s.Migrate(ctx); err != nil {
		t.Fatal(err)
	}
}
