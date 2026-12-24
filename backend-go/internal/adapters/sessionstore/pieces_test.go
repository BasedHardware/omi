package sessionstore

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// One owner holds 20,000 chunks. A question about one recording must find its chunks by capture
// time in the index and must not read the owner's other rows.
func TestPiecesPlan(t *testing.T) {
	s, q := testStore(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, `
 INSERT INTO queue_tenants(uid) SELECT 'u'||n FROM generate_series(1,500) n;
 INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s)
 SELECT 'u1','s'||n,'c'||n,n*10000,n*10000+3000 FROM generate_series(1,1000) n
 UNION ALL SELECT 'u'||(2+n%499),'s'||n,'c'||n,n*10000,n*10000+3000 FROM generate_series(1,1000) n;
 INSERT INTO session_chunks(uid,session_id,chunk_key,capture_start_s,capture_end_s,state,metadata)
 SELECT uid,session_id,encode(sha256(convert_to(uid||session_id||'-'||k,'UTF8')),'hex'),capture_start_s+k*150,capture_start_s+k*150+150,'complete',
     jsonb_build_object('source','omi','client_device_id','phone','language',repeat('x',400))
 FROM sessions CROSS JOIN generate_series(0,19) k;
 ANALYZE queue_tenants; ANALYZE sessions; ANALYZE session_chunks;`); err != nil {
		t.Fatal(err)
	}
	window := PieceWindow{Conversation: "c500", Source: "omi", Device: "phone", Start: 5000000, End: 5003000}
	for mode, plan := range uploadPlans(t, s, piecesSQL, "u1", window.Conversation, window.Source, window.Device, window.Start, window.End, "", 257) {
		byTime := false
		plan.walk(func(n uploadPlanNode) {
			byTime = byTime || n.Index == "session_chunks_order"
			if n.Type == "Seq Scan" && (n.Relation == "session_chunks" || n.Relation == "sessions" || n.Relation == "queue_tenants") {
				t.Errorf("%s: Seq Scan on %s", mode, n.Relation)
			}
		})
		if !byTime {
			t.Errorf("%s: chunks were not found by capture time", mode)
		}
	}
	err := q.Tenant(ctx, "u1", func(sc *queue.Scope) error {
		pieces, err := s.Pieces(ctx, sc.Admitting(), window, "", 257)
		if len(pieces) != 20 {
			t.Errorf("listed %d pieces, want 20", len(pieces))
		}
		return err
	})
	if err != nil {
		t.Fatal(err)
	}
}
