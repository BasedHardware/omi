package main

import (
	"encoding/json"
	"net/http"
	"os"
	"strings"
	"testing"
)

type evidenceReply struct {
	Gone   bool                   `json:"gone"`
	Pieces []sessionEvidencePiece `json:"pieces"`
}

func (f sessionAudioFixture) evidence(uid string, results bool, keys ...string) evidenceReply {
	f.t.Helper()
	body, err := json.Marshal(map[string]any{"keys": keys, "results": results})
	if err != nil {
		f.t.Fatal(err)
	}
	code, raw := f.raw(uid, sessionEvidencePath, string(body))
	var reply evidenceReply
	if code != http.StatusOK || json.Unmarshal(raw, &reply) != nil {
		f.t.Fatalf("evidence = %d %s", code, raw)
	}
	return reply
}

func (f sessionAudioFixture) keys(id string) (keys []string) {
	f.t.Helper()
	if err := f.pool.QueryRow(f.t.Context(), "SELECT array_agg(chunk_key ORDER BY chunk_key) FROM session_chunks WHERE session_id=$1", id).Scan(&keys); err != nil {
		f.t.Fatal(err)
	}
	return keys
}

func canonicalJSON(t *testing.T, raw []byte) string {
	t.Helper()
	var value any
	if err := json.Unmarshal(raw, &value); err != nil {
		t.Fatal(err)
	}
	sorted, err := json.Marshal(value)
	if err != nil {
		t.Fatal(err)
	}
	return string(sorted)
}

// Python reads exactly this answer: see backend/tests/unit/test_go_units.py.
func TestSessionEvidenceMatchesTheAnswerPythonReads(t *testing.T) {
	t.Parallel()
	raw, err := os.ReadFile("../../../backend/tests/fixtures/go_unit_evidence.json")
	if err != nil {
		t.Fatal(err)
	}
	var fixture struct {
		UID       string `json:"uid"`
		Recording string `json:"recording"`
		Pieces    []struct {
			Key    string          `json:"key"`
			Start  float64         `json:"start"`
			End    float64         `json:"end"`
			Result json.RawMessage `json:"result"`
		} `json:"pieces"`
		Reply json.RawMessage `json:"reply"`
	}
	if err = json.Unmarshal(raw, &fixture); err != nil {
		t.Fatal(err)
	}
	f := newSessionAudioFixture(t)
	f.exec("INSERT INTO queue_tenants(uid) VALUES ($1)", fixture.UID)
	f.exec(`INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,revision,flushed,last_result_at)
		VALUES ($1,$2,$2,$3,$4,2,2,now())`, fixture.UID, fixture.Recording, fixture.Pieces[0].Start, fixture.Pieces[1].End)
	var keys []string
	for i, p := range fixture.Pieces {
		keys = append(keys, p.Key)
		f.exec(`INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,settled_at,object_uri,object_generation,metadata,result,speech_seconds)
			VALUES ($1,$2,$3,$4,$5,'complete',now(),'gs://staging/'||$2,$6,'{"privacy_generation":4,"source":"omi","language":"en"}',$7,1)`,
			fixture.UID, p.Key, fixture.Recording, p.Start, p.End, i+7, string(p.Result))
	}
	body, err := json.Marshal(map[string]any{"keys": keys, "results": true})
	if err != nil {
		t.Fatal(err)
	}
	code, answer := f.raw(fixture.UID, sessionEvidencePath, string(body))
	if code != http.StatusOK || canonicalJSON(t, answer) != canonicalJSON(t, fixture.Reply) {
		t.Fatalf("answer %d differs from the fixture, got:\n%s", code, answer)
	}
}

func TestSessionEvidenceShowsOnlyWhatItsOwnerMayStillUse(t *testing.T) {
	t.Parallel()
	for name, c := range map[string]struct {
		uid, change, state string
	}{
		"published":                  {"owner", "", "ready"},
		"another owner":              {"other", "", ""},
		"not written yet":            {"owner", "UPDATE session_chunks SET result_revision=9", ""},
		"withheld from the card":     {"owner", `UPDATE session_chunks SET metadata=metadata||'{"phone_retry_blocked":true}'`, ""},
		"recording deleted":          {"owner", "UPDATE sessions SET deleted_at=now()", "refused"},
		"conversation being purged":  {"owner", "INSERT INTO session_privacy_purges(uid,conversation_id,fenced_at) VALUES ('owner','conv-a',now())", "refused"},
		"account being purged":       {"owner", "INSERT INTO session_privacy_purges(uid,conversation_id,fenced_at) VALUES ('owner','',now())", "refused"},
		"account refused":            {"owner", "INSERT INTO session_owner_privacy(uid,revision,generation,memo_token,refused,deleting) VALUES ('owner',now(),0,'',true,false)", "refused"},
		"cloud sync turned off":      {"owner", "INSERT INTO session_owner_privacy(uid,revision,generation,memo_token,refused,deleting,purge_staging) VALUES ('owner',now(),0,'',false,false,true)", "refused"},
		"cloud sync was off":         {"owner", "UPDATE session_chunks SET audio_state='sync_off'", "refused"},
		"audio deleted":              {"owner", "UPDATE session_chunks SET object_uri=NULL,object_generation=NULL", "expired"},
		"audio deletion scheduled":   {"owner", "UPDATE session_chunks SET staging_purge_at=now()+interval '1 minute'", "expired"},
		"audio past its age limit":   {"owner", "UPDATE session_chunks SET received_at=now()-interval '14 days',object_generation=7", "expired"},
		"audio deletion conditional": {"owner", "UPDATE session_chunks SET staging_purge_if_refused_at=now()", "expired"},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			f := newSessionAudioFixture(t)
			f.seed("owner", "bss_a", "conv-a", 1)
			f.exec("INSERT INTO queue_tenants(uid) VALUES ('other')")
			if c.change != "" {
				f.exec(c.change)
			}
			reply := f.evidence(c.uid, true, f.keys("bss_a")...)
			if c.state == "" {
				if len(reply.Pieces) != 0 {
					t.Fatalf("listed %+v", reply.Pieces)
				}
				return
			}
			if len(reply.Pieces) != 1 || reply.Pieces[0].State != c.state {
				t.Fatalf("pieces = %+v, want %s", reply.Pieces, c.state)
			}
			got := reply.Pieces[0]
			if ready := c.state == "ready"; ready != (got.Result != nil) || ready != (got.Audio != "") || ready != (got.Conversation != "") {
				t.Fatalf("a %s piece answered %+v", c.state, got)
			}
		})
	}
}

func TestSessionEvidenceBoundsQuestionAndAnswer(t *testing.T) {
	t.Parallel()
	f := newSessionAudioFixture(t)
	f.seed("owner", "bss_a", "conv-a", 3)
	keys := f.keys("bss_a")
	for _, piece := range f.evidence("owner", false, keys...).Pieces {
		if piece.Result != nil || piece.Digest == "" {
			t.Fatalf("a question without results answered %+v", piece)
		}
	}
	f.exec(`UPDATE session_chunks SET result=result||jsonb_build_object('pad',repeat('x',$1::int))`, sessionEvidenceBytes-100_000)
	reply := f.evidence("owner", true, keys...)
	if len(reply.Pieces) != 3 || reply.Pieces[0].Result == nil || reply.Pieces[1].Result != nil || reply.Pieces[2].Result != nil {
		t.Fatal("a large answer must hold the first result and leave out the rest")
	}
	if reply := f.evidence("nobody", true, keys...); len(reply.Pieces) != 0 {
		t.Fatal("an unknown owner was answered")
	}
	many, err := json.Marshal(map[string]any{"keys": strings.Split(strings.Repeat(keys[0]+" ", sessionEvidenceKeys)+keys[0], " ")})
	if err != nil {
		t.Fatal(err)
	}
	for _, body := range []string{`{}`, `{"keys":[]}`, `{"keys":["x"]}`, `{"keys":["` + keys[0] + `"],"uid":"other"}`, string(many)} {
		if code, _ := f.raw("owner", sessionEvidencePath, body); code != http.StatusUnprocessableEntity {
			t.Fatalf("%.60s = %d", body, code)
		}
	}
	if code, _ := f.raw("", sessionEvidencePath, `{"keys":["`+keys[0]+`"]}`); code != http.StatusUnauthorized {
		t.Fatalf("no owner = %d", code)
	}
}
