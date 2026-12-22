package sessionstore

import (
	"testing"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// A chunk that failed only on its hold deadline was never sent, so it starts over
// on its own route and keeps both vendor sends.
func TestReopenedHoldStartsFresh(t *testing.T) {
	for name, row := range map[string]struct {
		route       session.Route
		change      string
		want        session.State
		wantsResend bool
	}{
		"vendor":               {route: session.Modulate, want: session.Pending},
		"gpu":                  {route: session.GPU, want: session.Pending},
		"held for its second":  {route: session.Soniox, change: `metadata='{"vendor_resend":"refused"}'`, want: session.Pending, wantsResend: true},
		"failed before a hold": {route: session.Modulate, change: "allowance_deadline=NULL", want: session.Failed},
		"refused while held":   {route: session.Modulate, change: "staging_purge_at=now()", want: session.Failed},
	} {
		t.Run(name, func(t *testing.T) {
			s := openTestStore(t)
			ctx := t.Context()
			change := row.change
			if change == "" {
				change = "attempts=3"
			}
			for _, sql := range []string{
				"INSERT INTO queue_tenants(uid) VALUES ('owner')",
				"INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s) VALUES ('owner','s1',1,11)",
				`INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,route,object_uri,object_generation,
					attempts,allowance_deadline,settled_at,metadata)
					VALUES ('owner','held','s1',1,11,'failed','` + string(row.route) + `','gs://fixture/held',7,3,now()-interval '1 minute',now(),'{}')`,
				"UPDATE session_chunks SET " + change,
			} {
				if _, err := s.pool.Exec(ctx, sql); err != nil {
					t.Fatal(err)
				}
			}
			if err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
				_, err := s.reopenChunks(ctx, tx, "owner", []string{"held"}, "hold_released", DefaultMaxAttempts)
				return err
			}); err != nil {
				t.Fatal(err)
			}
			var state session.State
			var route session.Route
			var resent, ready bool
			var attempts int
			if err := s.pool.QueryRow(ctx, `SELECT state,route,metadata ? 'vendor_resend',attempts,
				allowance_deadline IS NULL AND settled_at IS NULL AND ready_at<=now() FROM session_chunks`).Scan(&state, &route, &resent, &attempts, &ready); err != nil {
				t.Fatal(err)
			}
			if state != row.want || route != row.route || resent != row.wantsResend ||
				state == session.Pending && (attempts != 0 || !ready) {
				t.Fatalf("chunk = %s on %s, resent %t, attempts %d, ready %t", state, route, resent, attempts, ready)
			}
		})
	}
}
