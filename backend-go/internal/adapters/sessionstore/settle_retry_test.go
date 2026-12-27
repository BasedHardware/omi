package sessionstore

import (
	"fmt"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// A sequence survives the rollback, so it counts attempts even when the
// error aborts all writes, including accounting, at the revision update.
func TestRetryOnlyAbortedSettlement(t *testing.T) {
	for _, tc := range []struct {
		name, code         string
		failures, attempts int
		success            bool
	}{
		{"one deadlock", "40P01", 1, 2, true},
		{"two deadlocks", "40P01", 2, 2, false},
		{"other failure", "P0001", 1, 1, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			withLockBench(t, func(b lockBench) {
				ctx := t.Context()
				held := b.granted(session.ExternalUpload)
				_, err := b.pool.Exec(ctx, `CREATE SEQUENCE attempts;
 CREATE FUNCTION fail_revision() RETURNS trigger LANGUAGE plpgsql AS $$
 BEGIN
 IF nextval('attempts') <= `+fmt.Sprint(tc.failures)+` THEN
 RAISE EXCEPTION 'abort settlement' USING ERRCODE='`+tc.code+`';
 END IF;
 RETURN NEW;
 END $$;
 CREATE TRIGGER abort_revision BEFORE UPDATE OF revision ON sessions FOR EACH ROW EXECUTE FUNCTION fail_revision()`)
				if err != nil {
					t.Fatal(err)
				}
				err = b.settleWords(ctx, held)
				var attempts, calls int
				if readErr := b.pool.QueryRow(ctx, "SELECT last_value,(SELECT COALESCE(sum(paid_calls),0) FROM owner_usage) FROM attempts").Scan(&attempts, &calls); readErr != nil {
					t.Fatal(readErr)
				}
				if (err == nil) != tc.success || attempts != tc.attempts {
					t.Fatalf("attempts=%d error=%v", attempts, err)
				}
				if tc.success {
					b.settled()
					if calls != 1 {
						t.Fatalf("paid calls=%d", calls)
					}
				} else if calls != 0 {
					t.Fatalf("charged after rollback: %d", calls)
				}
			})
		})
	}
}
