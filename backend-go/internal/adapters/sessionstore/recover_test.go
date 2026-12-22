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
			s, _ := testStore(t)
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
				_, err := s.reopenChunks(ctx, tx, `SELECT c.uid,c.chunk_key,c.route,`+reopenRoute+` AS next
					FROM session_chunks c JOIN sessions s USING(uid,session_id) WHERE `+reopenFence+` AND `+reopenRoute+` IS NOT NULL
					FOR UPDATE OF c`, "hold_released", DefaultMaxAttempts, true)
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

// A chunk reopened for another reason keeps its route, attempts and parking.
func TestReopenedParkedChunkStaysParked(t *testing.T) {
	s, _ := testStore(t)
	ctx := t.Context()
	for _, sql := range []string{
		"INSERT INTO queue_tenants(uid) VALUES ('owner')",
		"INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s) VALUES ('owner','s1',1,11)",
		`INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,route,object_uri,object_generation,
			attempts,ready_at,allowance_deadline,settled_at) VALUES ('owner','parked','s1',1,11,'failed','gpu','gs://fixture/parked',7,
			2,'infinity',now()+interval '1 day',now())`,
	} {
		if _, err := s.pool.Exec(ctx, sql); err != nil {
			t.Fatal(err)
		}
	}
	if err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		_, err := s.reopenChunks(ctx, tx, "SELECT uid,chunk_key,route,route AS next FROM session_chunks WHERE uid=$1 FOR UPDATE", "restored", "owner")
		return err
	}); err != nil {
		t.Fatal(err)
	}
	var kept bool
	if err := s.pool.QueryRow(ctx, `SELECT state='pending' AND route='gpu' AND attempts=2 AND ready_at='infinity'
		AND allowance_deadline>now() AND settled_at IS NULL FROM session_chunks`).Scan(&kept); err != nil || !kept {
		t.Fatalf("parked chunk changed: %t %v", kept, err)
	}
}
