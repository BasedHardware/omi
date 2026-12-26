package sessionstore

import (
	"strings"
	"testing"

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

// The full migration is approved as a whole, so one meant for another file would apply 023 before every server is ready
// for it.
func TestMigratePassesOverAHeldFile(t *testing.T) {
	for name := range strings.FieldsSeq(heldMigrations) {
		if _, err := migrations.ReadFile("migrations/" + name); err != nil || !ByHand(name) {
			t.Fatalf("%s is held, and servers do not start without it (%v)", name, err)
		}
	}
	defer func(names string) { heldMigrations = names }(heldMigrations)
	heldMigrations = HiddenSpeechFile
	h := queuetest.Open(t, queuetest.Policy())
	pool, err := pgxpool.New(t.Context(), h.URL)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(pool.Close)
	s := New(pool, h.Store)
	files, err := migrations.ReadDir("migrations")
	if err != nil {
		t.Fatal(err)
	}
	migrate := func(want int, hides bool) {
		t.Helper()
		if err := s.Migrate(t.Context()); err != nil {
			t.Fatal(err)
		}
		if err := s.checkSchema(t.Context(), pool, nil); err != nil {
			t.Fatal(err)
		}
		var got int
		if err := pool.QueryRow(t.Context(), "SELECT count(*) FROM schema_sessionstore").Scan(&got); err != nil || got != want {
			t.Fatalf("%d files are recorded, want %d (%v)", got, want, err)
		}
		if there, err := s.Hides(t.Context()); err != nil || there != hides {
			t.Fatalf("the tables are there: %t, want %t (%v)", there, hides, err)
		}
	}
	migrate(len(files)-1, false)
	migrate(len(files)-1, false)
	heldMigrations = ""
	migrate(len(files), true)
	// Holding a file that is applied changes nothing.
	heldMigrations = HiddenSpeechFile
	migrate(len(files), true)
}
