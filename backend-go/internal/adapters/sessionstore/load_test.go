package sessionstore

import (
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

// A login that may not see other logins' statements still counts them, in every database.
func TestStatementTimeCountsOtherLogins(t *testing.T) {
	h := queuetest.Open(t, queuetest.Policy())
	admin, err := pgxpool.New(t.Context(), h.URL)
	if err != nil {
		t.Fatal(err)
	}
	defer admin.Close()
	config := admin.Config()
	config.ConnConfig.Database = "postgres"
	config.ConnConfig.RuntimeParams["role"] = "pg_checkpoint" // Built in, and may not read other logins' activity.
	reader, err := pgxpool.NewWithConfig(t.Context(), config)
	if err != nil {
		t.Fatal(err)
	}
	defer reader.Close()
	s := New(reader, nil)
	before, err := s.StatementTime(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	if _, err = admin.Exec(t.Context(), "SELECT count(*) FROM pg_class,pg_sleep(1)"); err != nil {
		t.Fatal(err)
	}
	// The time is published by a later statement of the same connection that reads a table, at most once a second.
	for deadline := time.Now().Add(10 * time.Second); ; time.Sleep(100 * time.Millisecond) {
		if _, err = admin.Exec(t.Context(), "SELECT count(*) FROM pg_class"); err != nil {
			t.Fatal(err)
		}
		after, readErr := s.StatementTime(t.Context())
		if readErr != nil {
			t.Fatal(readErr)
		}
		if after-before >= time.Minute {
			t.Fatalf("a statement of one second added %v", after-before)
		}
		if after-before >= 900*time.Millisecond {
			return
		}
		if time.Now().After(deadline) {
			t.Fatalf("a statement of one second added %v", after-before)
		}
	}
}
