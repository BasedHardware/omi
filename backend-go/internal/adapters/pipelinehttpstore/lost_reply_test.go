package pipelinehttpstore

import (
	"os"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

// The commit lands, its reply is lost, and the client runs the claim again over its own lease.
func TestAClaimWhoseCommitReplyWasLostIsStillOurs(t *testing.T) {
	const now = 1700000000
	id := redistest.Unique(t, "job")
	for _, tc := range []struct {
		name, path, field string
		row               row
		work              work
		check             func(claim, row) bool
	}{
		{"finalization", "conversation_finalization_jobs/" + id, "lease_expires_at",
			row{"uid": "u", "conversation_id": "c", "status": "queued", "dispatch_generation": 1, "lease_epoch": 3},
			work{Kind: "finalize", ID: id, Generation: 1, Stage: "dev"},
			func(cl claim, m row) bool {
				return cl.Work.Epoch == 4 && m["lease_epoch"] == int64(4) && m["worker_claim_count"] == int64(1) && m["attempt_count"] == int64(0)
			}},
		{"enrichment outbox", "sync_reprocess_outbox/" + id, "claim_attempts",
			row{"uid": "u", "task_token": "t", "due_at": now - 1},
			work{Kind: "enrichment", ID: id, Token: "t", Stage: "dev"},
			func(cl claim, m row) bool { return m["owner"] == cl.Work.Lock && m["claim_attempts"] == int64(1) }},
		{"quarantine recovery", "", "recovery_lock",
			row{"owner_id": "u", "state": "quarantined"},
			work{ID: id, Stage: "dev", Action: "recover"},
			func(cl claim, m row) bool { return m["recovery_lock"] == cl.Work.Lock }},
	} {
		t.Run(tc.name, func(t *testing.T) {
			redis := redistest.Open(t, os.Getenv)
			db, lost := docstoretest.OpenLossy(t, tc.field)
			store := Store{DB: db.Store, Redis: redis, Clock: clock.Fixed{T: time.Unix(now, 0)}}
			path := tc.path
			if path == "" {
				path = collectionFor(tc.work) + "/" + id
			}
			if _, err := db.Raw.Doc(path).Set(t.Context(), tc.row); err != nil {
				t.Fatal(err)
			}
			cl, err := store.Claim(t.Context(), service(t), tc.work)
			if err != nil || cl.Stop != "" || lost() != 1 {
				t.Fatalf("claim stopped with %q %q, %v after %d lost replies", cl.Stop, cl.Reason, err, lost())
			}
			doc, err := db.Raw.Doc(path).Get(t.Context())
			if err != nil {
				t.Fatal(err)
			}
			if !tc.check(cl, doc.Data()) {
				t.Fatalf("claim %+v left %v", cl.Work, doc.Data())
			}
			again, err := store.Claim(t.Context(), service(t), tc.work)
			if err != nil || again.Stop == "" {
				t.Fatalf("a second worker claimed held work: %+v, %v", again, err)
			}
		})
	}
}
