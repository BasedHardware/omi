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

// read adds up the rows of one table that a plan read, kept or not.
func (n readNode) read(relation string) (rows float64) {
	if n.Relation == relation {
		rows = (n.Rows + n.Removed) * n.Loops
	}
	for _, child := range n.Plans {
		rows += child.read(relation)
	}
	return rows
}

// The owner has 50,000 chunks: a week recorded without a pause in one session, as much silence, 1,000 short
// sessions before that, another device with three long sessions at a time that have no conversation yet, and,
// at the very start, 300 sessions at a time.
func TestPiecesReadABoundedPartOfALargeOwner(t *testing.T) {
	t.Parallel()
	s, q := testStore(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, `
 INSERT INTO queue_tenants(uid) SELECT 'u'||n FROM generate_series(1,500) n;
 INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s)
 SELECT 'u1','s'||n,'c'||n,n*1000,n*1000+30 FROM generate_series(1,1000) n
 UNION ALL SELECT 'u'||(2+n%499),'s'||n,'c'||n,n*1000,n*1000+30 FROM generate_series(1,20000) n
 UNION ALL VALUES ('u1','long','long',2000000,2600000)
 UNION ALL SELECT 'u1','mac'||n,NULL,2300000,2360000 FROM generate_series(1,3) n
 UNION ALL SELECT 'u1','crowd'||n,NULL,100,900 FROM generate_series(1,300) n;
 INSERT INTO session_chunks(uid,session_id,chunk_key,capture_start_s,capture_end_s,state,metadata)
 SELECT uid,session_id,encode(sha256(convert_to(uid||COALESCE(session_id,'')||start,'UTF8')),'hex'),start,start+30,state,
     jsonb_build_object('source','omi','client_device_id',CASE WHEN session_id LIKE 'mac%' THEN 'mac' ELSE 'phone' END,'language',repeat('x',400))
 FROM (SELECT uid,session_id,capture_start_s AS start,'complete' AS state FROM sessions WHERE session_id<>'long' AND conversation_id<>''
     UNION ALL SELECT 'u1','mac'||m,2300000+n*30,'complete' FROM generate_series(1,3) m,generate_series(0,1999) n
     UNION ALL SELECT 'u1','crowd'||m,100+n*70,'complete' FROM generate_series(1,300) m,generate_series(0,9) n
     UNION ALL SELECT 'u1','long',2000000+n*30,'complete' FROM generate_series(0,19999) n
     UNION ALL SELECT 'u1',NULL,2000000+n*30,'silent' FROM generate_series(0,19999) n) seeded;
 ANALYZE queue_tenants; ANALYZE sessions; ANALYZE session_chunks;`); err != nil {
		t.Fatal(err)
	}
	for name, c := range map[string]struct {
		conversation, device string
		start, end           float64
		pieces               int
		read                 float64
	}{
		"ten minutes of the week":           {"c500", "phone", 2300000, 2300600, 40, 3000},
		"the same, for that very recording": {"long", "phone", 2300000, 2300600, 40, 3000},
		"the same, for the other device":    {"c500", "mac", 2300000, 2300600, 60, 3000},
		"a day of it is too long":           {"long", "phone", 2300000, 2386400, 0, 3000},
		"one old short recording":           {"c500", "phone", 500000, 500030, 1, 100},
		"300 sessions at a time":            {"c500", "phone", 100, 900, 0, 0},
	} {
		w := PieceWindow{Conversation: c.conversation, Source: "omi", Device: c.device, Start: c.start, End: c.end}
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
		if err = s.pool.QueryRow(ctx, "EXPLAIN (ANALYZE, FORMAT JSON) "+piecesSQL, "u1", w.Conversation, w.Source, w.Device, w.Start, w.End, 257, pieceSessions).Scan(&raw); err != nil {
			t.Fatal(err)
		}
		var plans []struct {
			Plan readNode `json:"Plan"`
		}
		if err = json.Unmarshal(raw, &plans); err != nil {
			t.Fatal(err)
		}
		chunks, sessions := plans[0].Plan.read("session_chunks"), plans[0].Plan.read("sessions")
		if t.Logf("%s: read %v chunks and %v sessions", name, chunks, sessions); chunks > c.read {
			t.Errorf("%s: read %v chunks, want at most %v", name, chunks, c.read)
		}
		if name == "300 sessions at a time" && sessions > pieceSessions+1 {
			t.Errorf("%s: read %v sessions", name, sessions)
		}
	}
	for mode, plan := range uploadPlans(t, s, piecesSQL, "u1", "c500", "omi", "phone", 500000.0, 500030.0, 257, pieceSessions) {
		plan.walk(func(n uploadPlanNode) {
			if n.Type == "Seq Scan" && (n.Relation == "session_chunks" || n.Relation == "sessions" || n.Relation == "queue_tenants") {
				t.Errorf("%s: Seq Scan on %s", mode, n.Relation)
			}
		})
	}
}
