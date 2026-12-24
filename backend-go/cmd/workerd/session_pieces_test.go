package main

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"maps"
	"net/http"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
)

const piecesWindow = `{"conversation_id":"card","source":"omi","client_device_id":"phone","start":1000,"end":2000%s}`

type piecesReply struct {
	Version int                  `json:"version"`
	Gone    bool                 `json:"gone"`
	More    bool                 `json:"more"`
	Pieces  []sessionstore.Piece `json:"pieces"`
}

func (f sessionAudioFixture) pieces(uid, extra string) piecesReply {
	f.t.Helper()
	code, raw := f.raw(uid, sessionPiecesPath, fmt.Sprintf(piecesWindow, extra))
	var reply piecesReply
	if err := json.Unmarshal(raw, &reply); code != http.StatusOK || err != nil || reply.Version != 1 {
		f.t.Fatalf("pieces = %d %s %v", code, raw, err)
	}
	return reply
}

func pieceKey(name string) string {
	sum := sha256.Sum256([]byte(name))
	return hex.EncodeToString(sum[:])
}

// states maps the seeded name of every listed piece to its state.
func (f sessionAudioFixture) states(reply piecesReply, names ...string) map[string]string {
	f.t.Helper()
	listed := map[string]string{}
	for _, name := range names {
		for _, piece := range reply.Pieces {
			if string(piece.Key) == pieceKey(name) {
				listed[name] = string(piece.State)
			}
		}
	}
	if len(listed) != len(reply.Pieces) {
		f.t.Fatalf("listed %v, but the reply has %d pieces", listed, len(reply.Pieces))
	}
	return listed
}

// session stores a session of one owner. An empty conversation is not bound yet.
func (f sessionAudioFixture) session(uid, id, conversation, target string, flushed int) {
	f.t.Helper()
	f.exec("INSERT INTO queue_tenants(uid) VALUES ($1) ON CONFLICT DO NOTHING", uid)
	f.exec(`INSERT INTO sessions(uid,session_id,conversation_id,target_conversation_id,capture_start_s,capture_end_s,revision,flushed,dirty_since)
		VALUES ($1,$2,NULLIF($3,''),$4,0,9000,3,$5::int,CASE WHEN $5::int<3 THEN now() END)`, uid, id, conversation, target, flushed)
}

type seededPiece struct {
	session, state, metadata string
	start, end               float64
	words                    bool
	revision                 int
}

func (f sessionAudioFixture) piece(uid, name string, p seededPiece) {
	f.t.Helper()
	var result *string
	if p.words {
		words := audioFixtureResult
		result = &words
	}
	if p.metadata == "" {
		p.metadata = `{"source":"omi","client_device_id":"phone"}`
	}
	f.exec(`INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,metadata,result,result_revision,lease_until,reservation,reserved_at)
		VALUES ($1,$2,NULLIF($3,''),$4,$5,$6,$7::jsonb,$8::jsonb,NULLIF($9::int,0),CASE WHEN $6='reserved' THEN now() END,
			CASE WHEN $6='reserved' THEN 'r' END,CASE WHEN $6='reserved' THEN now() END)`,
		uid, pieceKey(name), p.session, p.start, p.end, p.state, p.metadata, result, p.revision)
}

func TestSessionPiecesNameWhatHappenedToEachPiece(t *testing.T) {
	f := newSessionAudioFixture(t)
	f.session("owner", "s", "card", "", 2)
	want := map[string]string{}
	for name, p := range map[string]seededPiece{
		"text":              {state: "complete", words: true, revision: 2},
		"text old row":      {state: "complete", words: true},
		"working unwritten": {state: "complete", words: true, revision: 3},
		"working pending":   {state: "pending"},
		"working reserved":  {state: "reserved"},
		"no_words":          {state: "complete"},
		"failed":            {state: "failed"},
		"unknown refused": {state: "complete", words: true, revision: 2,
			metadata: `{"source":"omi","client_device_id":"phone","phone_retry":true,"phone_retry_blocked":true}`},
	} {
		p.session, p.start, p.end = "s", 1100, 1200
		f.piece("owner", name, p)
		want[name], _, _ = strings.Cut(name, " ")
	}
	names := []string{}
	for name := range want {
		names = append(names, name)
	}
	reply := f.pieces("owner", "")
	if got := f.states(reply, names...); !maps.Equal(got, want) {
		t.Fatalf("states = %v, want %v", got, want)
	}
	if p := reply.Pieces[0]; p.Start != 1100 || p.End != 1200 || reply.More {
		t.Fatalf("piece = %+v, more = %v", p, reply.More)
	}
	f.exec("UPDATE sessions SET flushed=0")
	if got := f.states(f.pieces("owner", ""), names...); got["text"] != "working" || got["text old row"] != "working" {
		t.Fatalf("nothing is written yet, but the states are %v", got)
	}
	f.exec("UPDATE sessions SET deleted_at=now()")
	for name, state := range f.states(f.pieces("owner", ""), names...) {
		if state != "unknown" {
			t.Errorf("%s in a deleted session = %s", name, state)
		}
	}
}

func TestSessionPiecesKeepUncertainAudioApart(t *testing.T) {
	const phone, other, nameless = `{"source":"omi","client_device_id":"phone"%s}`, `{"source":"omi","client_device_id":"mac"%s}`, `{"source":"omi"%s}`
	silent := func(metadata, extra string) seededPiece {
		return seededPiece{state: "silent", metadata: fmt.Sprintf(metadata, extra)}
	}
	heard := func(session, metadata string) seededPiece {
		return seededPiece{state: "complete", session: session, metadata: fmt.Sprintf(metadata, "")}
	}
	for name, c := range map[string]struct {
		piece seededPiece
		want  string
	}{
		"silence that names the card":           {silent(nameless, `,"conversation_id":"card"`), "silence"},
		"silence matched to the card":           {silent(nameless, `,"device_target":"card"`), "silence"},
		"silence of the same device":            {silent(phone, ""), "silence"},
		"silence of the same phone, not source": {silent(`{"source":"import","client_device_id":"phone"%s}`, ""), "unknown"},
		"silence without a device":              {silent(nameless, ""), "unknown"},
		"silence that names another card":       {silent(phone, `,"conversation_id":"else"`), "unknown"},
		"silence of another device":             {silent(other, ""), ""},
		"silence at a guessed time":             {silent(phone, `,"conversation_id":"card","untrusted_capture":true`), "unknown"},
		"another device in this card":           {heard("bound", other), "no_words"},
		"aimed at this card, not written yet":   {heard("aimed", other), "no_words"},
		"words for a card not taken yet":        {seededPiece{state: "complete", session: "untaken", words: true, revision: 1}, "working"},
		"same device, no card yet":              {heard("loose", phone), "no_words"},
		"no device, no card yet":                {heard("loose", nameless), "unknown"},
		"same device in another card":           {heard("elsewhere", phone), "unknown"},
		"no device in another card":             {heard("elsewhere", nameless), "unknown"},
		"another device in another card":        {heard("elsewhere", other), ""},
		"another device, no card yet":           {heard("loose", other), ""},
	} {
		t.Run(name, func(t *testing.T) {
			f := newSessionAudioFixture(t)
			f.session("owner", "bound", "card", "", 3)
			f.session("owner", "aimed", "", "card", 0)
			f.session("owner", "untaken", "", "card", 3)
			f.session("owner", "loose", "", "", 0)
			f.session("owner", "elsewhere", "else", "", 3)
			c.piece.start, c.piece.end = 1100, 1200
			f.piece("owner", name, c.piece)
			if got := f.states(f.pieces("owner", ""), name)[name]; got != c.want {
				t.Fatalf("state = %q, want %q", got, c.want)
			}
		})
	}
	t.Run("a record without a device", func(t *testing.T) {
		f := newSessionAudioFixture(t)
		f.exec("INSERT INTO queue_tenants(uid) VALUES ('owner')")
		for name, metadata := range map[string]string{"phone": phone, "nameless": nameless} {
			f.piece("owner", name, seededPiece{state: "silent", start: 1100, end: 1200, metadata: fmt.Sprintf(metadata, "")})
		}
		_, raw := f.raw("owner", sessionPiecesPath, `{"conversation_id":"card","source":"omi","start":1000,"end":2000}`)
		var reply piecesReply
		if err := json.Unmarshal(raw, &reply); err != nil {
			t.Fatal(err)
		}
		if got := f.states(reply, "phone", "nameless"); got["phone"] != "unknown" || got["nameless"] != "unknown" {
			t.Fatalf("states = %v", got)
		}
	})
}

func TestSessionPiecesReadOnlyTheWindowOfTheAskingOwner(t *testing.T) {
	f := newSessionAudioFixture(t)
	f.session("owner", "s", "card", "", 3)
	f.session("other", "s", "card", "", 3)
	guessed := `{"source":"omi","client_device_id":"phone","untrusted_capture":true}`
	names := []string{}
	for name, p := range map[string]seededPiece{
		"crosses the start": {start: 900, end: 1001}, "crosses the end": {start: 1999, end: 2100}, "covers all": {start: 1, end: 7201},
		"ends at the start": {start: 900, end: 1000}, "starts at the end": {start: 2000, end: 2100},
		"far, but its time is a guess": {start: 8000, end: 8100, metadata: guessed},
	} {
		p.session, p.state = "s", "complete"
		f.piece("owner", name, p)
		names = append(names, name)
	}
	f.piece("other", "of another owner", seededPiece{session: "s", state: "complete", start: 1100, end: 1200})
	want := map[string]string{"crosses the start": "no_words", "crosses the end": "no_words", "covers all": "no_words",
		"far, but its time is a guess": "unknown"}
	if got := f.states(f.pieces("owner", ""), names...); !maps.Equal(got, want) {
		t.Fatalf("states = %v, want %v", got, want)
	}
	if reply := f.pieces("nobody", ""); reply.Gone || reply.Pieces == nil || len(reply.Pieces) != 0 {
		t.Fatalf("an owner without audio here = %+v, want an empty list", reply)
	}
	if err := f.q.EraseQueue(t.Context(), "owner"); err != nil {
		t.Fatal(err)
	}
	if reply := f.pieces("owner", ""); !reply.Gone || len(reply.Pieces) != 0 {
		t.Fatalf("an erased owner = %+v", reply)
	}
}

func TestSessionPiecesPageFitsTheReader(t *testing.T) {
	f := newSessionAudioFixture(t)
	f.session("owner", "s", "card", "", 3)
	f.exec(`INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,metadata)
		SELECT 'owner',encode(sha256(convert_to('p'||i,'UTF8')),'hex'),'s',1000+i/3.0,1000+i/3.0+0.123456789,'complete','{"source":"omi","client_device_id":"phone"}'
		FROM generate_series(1,600) i`)
	seen, after := map[string]bool{}, ""
	for page := range 3 {
		_, raw := f.raw("owner", sessionPiecesPath, fmt.Sprintf(piecesWindow, `,"after":"`+after+`"`))
		reply := f.pieces("owner", `,"after":"`+after+`"`)
		if len(raw) > 64<<10 || reply.More != (page < 2) {
			t.Fatalf("page %d has %d bytes, more = %v", page, len(raw), reply.More)
		}
		for _, piece := range reply.Pieces {
			if seen[string(piece.Key)] || string(piece.Key) <= after {
				t.Fatalf("page %d repeats a piece", page)
			}
			after = string(piece.Key)
			seen[after] = true
		}
	}
	if len(seen) != 600 {
		t.Fatalf("listed %d pieces, want 600", len(seen))
	}
}

func TestSessionPiecesRefuseABadQuestion(t *testing.T) {
	f := newSessionAudioFixture(t)
	for name, body := range map[string]string{
		"no body":          `{}`,
		"no conversation":  `{"start":1000,"end":2000}`,
		"no time":          `{"conversation_id":"card"}`,
		"backwards":        `{"conversation_id":"card","start":2000,"end":1000}`,
		"more than a week": `{"conversation_id":"card","start":1000,"end":605801}`,
		"bad key":          `{"conversation_id":"card","start":1000,"end":2000,"after":"x"}`,
		"another owner":    `{"conversation_id":"card","start":1000,"end":2000,"uid":"other"}`,
		"two questions":    `{"conversation_id":"card","start":1000,"end":2000}{}`,
	} {
		if code, _ := f.raw("owner", sessionPiecesPath, body); code != http.StatusUnprocessableEntity {
			t.Errorf("%s = %d", name, code)
		}
	}
	if code, _ := f.raw("", sessionPiecesPath, fmt.Sprintf(piecesWindow, "")); code != http.StatusUnauthorized {
		t.Errorf("no owner = %d", code)
	}
}
