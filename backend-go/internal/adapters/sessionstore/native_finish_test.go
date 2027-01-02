package sessionstore

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestFinishRequiresEverySibling(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name, set string
		ready     bool
	}{
		{"running", "state='pending',result=NULL,result_revision=NULL", false},
		{"failed", "state='failed',result=NULL,result_revision=NULL", false},
		{"withheld", `metadata='{"phone_retry_blocked":true}'`, false},
		{"silence", "result=NULL", true},
		{"words", "state='complete'", true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			b := newLateBench(t)
			b.chunk("second", 2, "")
			b.exec("UPDATE session_chunks SET kind='native_record'")
			b.exec("UPDATE session_chunks SET " + tc.set + " WHERE chunk_key='second'")
			b.exec(`UPDATE sessions SET kind='native_record',revision=2,flushed=2,finish='{"job_id":"job","revision":1,"upload_revision":1,"sealed_at":2}'`)
			tx, err := b.s.pool.Begin(t.Context())
			if err != nil {
				t.Fatal(err)
			}
			defer func() {
				if rollbackErr := tx.Rollback(t.Context()); rollbackErr != nil {
					t.Error(rollbackErr)
				}
			}()
			row, _, err := readSession(t.Context(), tx, "owner", "sid", true)
			if err != nil {
				t.Fatal(err)
			}
			chunks, _, err := publishable(t.Context(), tx, &row)
			if err != nil {
				t.Fatal(err)
			}
			if row.Kind != session.NativeRecord || row.Drained != tc.ready || (len(chunks) == 2) != tc.ready {
				t.Fatalf("drained %v, chunks %d", row.Drained, len(chunks))
			}
			var promote bool
			if err := tx.QueryRow(t.Context(), "SELECT "+promotionDue+" FROM sessions s").Scan(&promote); err != nil || promote != tc.ready {
				t.Fatalf("promotion %v: %v", promote, err)
			}
		})
	}
}
