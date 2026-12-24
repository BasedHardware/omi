package sessionstore

import (
	"encoding/json"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

type readNode struct {
	Relation string     `json:"Relation Name"`
	Rows     float64    `json:"Actual Rows"`
	Removed  float64    `json:"Rows Removed by Filter"`
	Loops    float64    `json:"Actual Loops"`
	Plans    []readNode `json:"Plans"`
}

// chunkRows adds up the session_chunks rows a plan read, kept or not.
func (n readNode) chunkRows() (rows float64) {
	if n.Relation == "session_chunks" {
		rows = (n.Rows + n.Removed) * n.Loops
	}
	for _, child := range n.Plans {
		rows += child.chunkRows()
	}
	return rows
}

// The owner has 41,000 chunks: a week recorded without a pause in one session, as much silence, and 1,000
// short sessions before that. A session without a conversation is read whole once, as publication does.
func TestPiecesReadABoundedPartOfALargeOwner(t *testing.T) {
	s, q := testStore(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, `
 INSERT INTO queue_tenants(uid) SELECT 'u'||n FROM generate_series(1,500) n;
 INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s)
 SELECT 'u1','s'||n,'c'||n,n*1000,n*1000+30 FROM generate_series(1,1000) n
 UNION ALL SELECT 'u'||(2+n%499),'s'||n,'c'||n,n*1000,n*1000+30 FROM generate_series(1,20000) n
 UNION ALL VALUES ('u1','long','long',2000000,2600000);
 INSERT INTO session_chunks(uid,session_id,chunk_key,capture_start_s,capture_end_s,state,metadata)
 SELECT uid,session_id,encode(sha256(convert_to(uid||COALESCE(session_id,'')||start,'UTF8')),'hex'),start,start+30,state,
     jsonb_build_object('source','omi','client_device_id','phone','language',repeat('x',400))
 FROM (SELECT uid,session_id,capture_start_s AS start,'complete' AS state FROM sessions WHERE session_id<>'long'
     UNION ALL SELECT 'u1','long',2000000+n*30,'complete' FROM generate_series(0,19999) n
     UNION ALL SELECT 'u1',NULL,2000000+n*30,'silent' FROM generate_series(0,19999) n) seeded;
 ANALYZE queue_tenants; ANALYZE sessions; ANALYZE session_chunks;`); err != nil {
		t.Fatal(err)
	}
	for name, c := range map[string]struct {
		start, end float64
		pieces     int
		read       float64
	}{
		"half an hour of the week": {2300000, 2301800, 120, 2500},
		"a day of it is too long":  {2300000, 2386400, 0, 2500},
		"one old short recording":  {500000, 500030, 1, 100},
	} {
		w := PieceWindow{Conversation: "c500", Source: "omi", Device: "phone", Start: c.start, End: c.end}
		err := q.Tenant(ctx, "u1", func(sc *queue.Scope) error {
			pieces, whole, err := s.Pieces(ctx, sc.Admitting(), w, 256, func(session.Chunk) bool { return true })
			if len(pieces) != c.pieces || whole != (c.pieces > 0) {
				t.Errorf("%s: %d pieces, whole = %v", name, len(pieces), whole)
			}
			return err
		})
		if err != nil {
			t.Fatal(err)
		}
		var raw []byte
		if err = s.pool.QueryRow(ctx, "EXPLAIN (ANALYZE, FORMAT JSON) "+piecesSQL, "u1", w.Conversation, w.Source, w.Device, w.Start, w.End, 257).Scan(&raw); err != nil {
			t.Fatal(err)
		}
		var plans []struct {
			Plan readNode `json:"Plan"`
		}
		if err = json.Unmarshal(raw, &plans); err != nil {
			t.Fatal(err)
		}
		if read := plans[0].Plan.chunkRows(); read > c.read {
			t.Errorf("%s: read %v chunk rows, want at most %v", name, read, c.read)
		} else {
			t.Logf("%s: read %v chunk rows", name, read)
		}
	}
	for mode, plan := range uploadPlans(t, s, piecesSQL, "u1", "c500", "omi", "phone", 500000.0, 500030.0, 257) {
		plan.walk(func(n uploadPlanNode) {
			if n.Type == "Seq Scan" && (n.Relation == "session_chunks" || n.Relation == "sessions" || n.Relation == "queue_tenants") {
				t.Errorf("%s: Seq Scan on %s", mode, n.Relation)
			}
		})
	}
}
