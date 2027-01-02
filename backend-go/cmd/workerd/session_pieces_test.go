package main

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"maps"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
)

const piecesWindow = `{"conversation_id":"card","source":"omi","client_device_id":"phone","start":1000,"end":2000}`

type piecesReply struct {
	Version int                  `json:"version"`
	Gone    bool                 `json:"gone"`
	TooMany bool                 `json:"too_many"`
	Pieces  []sessionstore.Piece `json:"pieces"`
}

func (f sessionAudioFixture) pieces(uid string) piecesReply {
	f.t.Helper()
	return f.piecesOf(uid, piecesWindow)
}

func (f sessionAudioFixture) piecesOf(uid, body string) piecesReply {
	f.t.Helper()
	code, raw := f.raw(uid, sessionPiecesPath, body)
	var reply piecesReply
	if err := json.Unmarshal(raw, &reply); code != http.StatusOK || err != nil || reply.Version != 1 {
		f.t.Fatalf("pieces = %d %s %v", code, raw, err)
	}
	return reply
}

func TestAPiecesQuestionIsTimed(t *testing.T) {
	f, registry := newSessionAudioFixture(t), prometheus.NewRegistry()
	edge := sessionHTTP{queue: f.q, store: f.s, observePieces: newPiecesTimes(registry)}
	for _, body := range []string{piecesWindow, `{}`} {
		edge.pieces(httptest.NewRecorder(), httptest.NewRequestWithContext(t.Context(), http.MethodPost, sessionPiecesPath, strings.NewReader(body)), "owner")
	}
	families, err := registry.Gather()
	if err != nil || len(families) != 1 || families[0].GetName() != "omi_session_pieces_seconds" {
		t.Fatalf("metrics %v %v", families, err)
	}
	if n := families[0].GetMetric()[0].GetHistogram().GetSampleCount(); n != 1 {
		t.Fatalf("timed %d questions, want the one that was asked", n)
	}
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
	result                   string // Another stored result than one good word.
	revision                 int
}

func (f sessionAudioFixture) piece(uid, name string, p seededPiece) {
	f.t.Helper()
	var result *string
	if p.words {
		words := fmt.Sprintf(`{"audio_seconds":%v,"speech_seconds":1,"words":[{"word":"hi","timestamp":[0,1]}]}`, p.end-p.start)
		result = &words
	}
	if p.result != "" {
		result = &p.result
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
	t.Parallel()
	f := newSessionAudioFixture(t)
	f.session("owner", "s", "card", "", 2)
	want := map[string]string{}
	for name, p := range map[string]seededPiece{
		"text":                {state: "complete", words: true, revision: 2},
		"text beside":         {state: "complete", words: true, revision: 1},
		"working old row":     {state: "complete", words: true},
		"unknown withheld":    {state: "complete", revision: 2},
		"unknown empty retry": {state: "complete", metadata: `{"source":"omi","client_device_id":"phone","phone_retry":true}`},
		"unknown unread": {state: "complete", revision: 2,
			result: `{"audio_seconds":100,"speech_seconds":1,"words":[{"word":"hi","timestamp":[0]}]}`},
		"unknown says nothing": {state: "complete", revision: 2, result: `{"audio_seconds":100,"speech_seconds":1,"words":[{"word":" ","timestamp":[0,1]}]}`},
		"working unwritten":    {state: "complete", words: true, revision: 3},
		"working pending":      {state: "pending"},
		"working reserved":     {state: "reserved"},
		"no_words":             {state: "complete"},
		"speech_no_text":       {state: "complete", metadata: `{"source":"omi","client_device_id":"phone","speech_detected_no_text":true}`},
		"unknown heard retry": {state: "complete",
			metadata: `{"source":"omi","client_device_id":"phone","phone_retry":true,"speech_detected_no_text":true}`},
		"failed": {state: "failed"},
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
	reply := f.pieces("owner")
	if got := f.states(reply, names...); !maps.Equal(got, want) {
		t.Fatalf("states = %v, want %v", got, want)
	}
	if p := reply.Pieces[0]; p.Start != 1100 || p.End != 1200 {
		t.Fatalf("piece = %+v", p)
	}
	f.exec("UPDATE sessions SET flushed=3,dirty_since=NULL")
	if got := f.states(f.pieces("owner"), names...); got["working unwritten"] != "text" || got["working old row"] != "text" {
		t.Fatalf("all is written, but the states are %v", got)
	}
	// Closing sets flushed even when a result was skipped, and an old one does not say which it was.
	f.exec("UPDATE sessions SET closed_at=now()")
	if got := f.states(f.pieces("owner"), names...); got["working old row"] != "unknown" || got["text"] != "text" || got["no_words"] != "no_words" {
		t.Fatalf("a closed session = %v", got)
	}
	f.exec("UPDATE sessions SET closed_at=NULL")
	// A corrected native recording keeps its own line, and nothing here says so.
	f.exec("UPDATE sessions SET kind='native_record'")
	if got := f.states(f.pieces("owner"), names...); got["text"] != "unknown" || got["no_words"] != "no_words" || got["working pending"] != "working" {
		t.Fatalf("a native recording = %v", got)
	}
	f.exec("UPDATE sessions SET flushed=0,dirty_since=now(),kind='wal'")
	if got := f.states(f.pieces("owner"), names...); got["text"] != "working" || got["working old row"] != "working" {
		t.Fatalf("nothing is written yet, but the states are %v", got)
	}
	f.exec("UPDATE sessions SET flushed=0,revision=0,dirty_since=NULL") // Closed before any word was shown.
	if got := f.states(f.pieces("owner"), names...); got["text"] != "working" || got["working old row"] != "working" {
		t.Fatalf("no word was ever shown, but the states are %v", got)
	}
	f.exec("UPDATE sessions SET deleted_at=now()")
	for name, state := range f.states(f.pieces("owner"), names...) {
		if state != "unknown" {
			t.Errorf("%s in a deleted session = %s", name, state)
		}
	}
}

func TestSessionPiecesKeepUncertainAudioApart(t *testing.T) {
	t.Parallel()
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
		"other silence that names the card":     {silent(other, `,"conversation_id":"card"`), "silence"},
		"other silence matched to the card":     {silent(other, `,"device_target":"card"`), "silence"},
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
		"matched through a sibling":             {heard("matched", nameless), "no_words"},
		"matched elsewhere through a sibling":   {heard("matched elsewhere", phone), "unknown"},
		"siblings that disagree":                {heard("matched twice", phone), "unknown"},
		"a sibling with a lower name":           {heard("matched low", phone), "unknown"},
		"a sibling with a higher name":          {heard("matched high", phone), "unknown"},
		"a live card that got lost":             {heard("lost", phone), "unknown"},
		"another device, siblings disagree":     {heard("matched twice", other), "unknown"},
		"aimed here, written elsewhere":         {heard("moved", other), "unknown"},
		"matched here, written elsewhere":       {heard("rematched", phone), "unknown"},
		"the same from another device":          {heard("rematched", other), ""},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			f := newSessionAudioFixture(t)
			f.session("owner", "bound", "card", "", 3)
			f.session("owner", "aimed", "", "card", 0)
			f.session("owner", "untaken", "", "card", 3)
			f.session("owner", "loose", "", "", 0)
			f.session("owner", "elsewhere", "else", "", 3)
			// Only the first chunk of a session keeps its match, and it can lie outside the window.
			for session, targets := range map[string][]string{
				"matched": {"card"}, "matched elsewhere": {"else"}, "rematched": {"card"},
				"matched twice": {"aaa", "card", "else"}, "matched low": {"aaa", "card"}, "matched high": {"card", "else"},
			} {
				bound := ""
				if session == "rematched" {
					bound = "third"
				}
				f.session("owner", session, bound, "", 0)
				for i, target := range targets {
					f.piece("owner", session+target, seededPiece{session: session, state: "complete", start: 100 + float64(i), end: 110,
						metadata: fmt.Sprintf(phone, `,"device_target":"`+target+`"`)})
				}
			}
			f.session("owner", "lost", "", "", 0)
			f.session("owner", "moved", "second", "card", 3)
			f.exec("UPDATE sessions SET live=true WHERE session_id='lost'")
			c.piece.start, c.piece.end = 1100, 1200
			f.piece("owner", name, c.piece)
			if got := f.states(f.pieces("owner"), name)[name]; got != c.want {
				t.Fatalf("state = %q, want %q", got, c.want)
			}
		})
	}
	t.Run("a record without a device", func(t *testing.T) {
		t.Parallel()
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
	t.Parallel()
	f := newSessionAudioFixture(t)
	f.session("owner", "s", "card", "", 3)
	f.session("other", "s", "card", "", 3)
	guessed := `{"source":"omi","client_device_id":"phone","untrusted_capture":true}`
	names := []string{}
	for name, p := range map[string]seededPiece{
		"crosses the start": {start: 900, end: 1001}, "crosses the end": {start: 1999, end: 2100}, "covers all": {start: 1, end: 7201},
		"ends at the start": {start: 900, end: 1000}, "starts at the end": {start: 2000, end: 2100},
		"here by a guess": {start: 1500, end: 1600, metadata: guessed}, "elsewhere by a guess": {start: 8000, end: 8100, metadata: guessed},
	} {
		p.session, p.state = "s", "complete"
		f.piece("owner", name, p)
		names = append(names, name)
	}
	f.piece("other", "of another owner", seededPiece{session: "s", state: "complete", start: 1100, end: 1200})
	want := map[string]string{"crosses the start": "no_words", "crosses the end": "no_words", "covers all": "no_words",
		"here by a guess": "unknown"}
	if got := f.states(f.pieces("owner"), names...); !maps.Equal(got, want) {
		t.Fatalf("states = %v, want %v", got, want)
	}
	if reply := f.pieces("nobody"); reply.Gone || reply.Pieces == nil || len(reply.Pieces) != 0 {
		t.Fatalf("an owner without audio here = %+v, want an empty list", reply)
	}
	if err := f.q.EraseQueue(t.Context(), "owner"); err != nil {
		t.Fatal(err)
	}
	if reply := f.pieces("owner"); !reply.Gone || len(reply.Pieces) != 0 {
		t.Fatalf("an erased owner = %+v", reply)
	}
}

func TestSessionPiecesAnswerWholeOrNotAtAll(t *testing.T) {
	t.Parallel()
	f := newSessionAudioFixture(t)
	f.session("owner", "s", "card", "", 3)
	seed := func(from, to int, session, state, device string) {
		f.exec(`INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,metadata)
			SELECT 'owner',encode(sha256(convert_to('p'||i,'UTF8')),'hex'),NULLIF($3,''),1000+i/3.0,1000+i/3.0+0.123456789,$4,
				jsonb_build_object('source','omi','client_device_id',$5::text)
			FROM generate_series($1::int,$2::int) i`, from, to, session, state, device)
	}
	seed(1, 200, "s", "complete", "phone")
	seed(201, 256, "", "silent", "phone")
	_, raw := f.raw("owner", sessionPiecesPath, piecesWindow)
	if reply := f.pieces("owner"); reply.TooMany || len(reply.Pieces) != 256 || len(raw) > 64<<10 {
		t.Fatalf("a full answer has %d pieces in %d bytes, too many = %v", len(reply.Pieces), len(raw), reply.TooMany)
	}
	// Audio that is left out counts as well: the bound is on the work.
	seed(257, 257, "", "silent", "mac")
	if reply := f.pieces("owner"); !reply.TooMany || reply.Pieces != nil {
		t.Fatalf("too long a stretch = %d pieces, too many = %v", len(reply.Pieces), reply.TooMany)
	}
	half := strings.Replace(piecesWindow, `"end":2000`, `"end":1040`, 1)
	if reply := f.piecesOf("owner", half); reply.TooMany || len(reply.Pieces) != 119 {
		t.Fatalf("a shorter stretch = %d pieces, too many = %v", len(reply.Pieces), reply.TooMany)
	}
}

// A session that is too long to look through, or a crowd of sessions, never answers with a guess.
func TestSessionPiecesStopAtTooMuchToRead(t *testing.T) {
	t.Parallel()
	f := newSessionAudioFixture(t)
	f.session("owner", "loose", "", "", 0)
	seed := func(from, to int) {
		f.exec(`INSERT INTO session_chunks(uid,session_id,chunk_key,capture_start_s,capture_end_s,state,metadata)
			SELECT 'owner','loose',encode(sha256(convert_to('p'||i,'UTF8')),'hex'),3000+i,3001+i,'complete','{}'::jsonb
			FROM generate_series($1::int,$2::int) i`, from, to)
	}
	seed(1, 255)
	f.piece("owner", "same phone", seededPiece{session: "loose", state: "complete", start: 1100, end: 1200})
	if got := f.states(f.pieces("owner"), "same phone"); got["same phone"] != "no_words" {
		t.Fatalf("256 chunks of a session = %v", got)
	}
	seed(256, 256)
	if got := f.states(f.pieces("owner"), "same phone"); got["same phone"] != "unknown" {
		t.Fatalf("257 chunks of a session = %v, want unknown: a further one may name another card", got)
	}
	f.exec("DELETE FROM session_chunks")
	for i := 1; i < 32; i++ {
		f.session("owner", fmt.Sprint("beside", i), "", "", 0)
	}
	if reply := f.pieces("owner"); reply.TooMany || reply.Pieces == nil {
		t.Fatalf("32 sessions at a time = %+v", reply)
	}
	f.session("owner", "one more", "", "", 0)
	if reply := f.pieces("owner"); !reply.TooMany || reply.Pieces != nil {
		t.Fatalf("33 sessions at a time = %+v", reply)
	}
}

func TestSessionPiecesRefuseABadQuestion(t *testing.T) {
	t.Parallel()
	f := newSessionAudioFixture(t)
	for name, body := range map[string]string{
		"no body":         `{}`,
		"no conversation": `{"start":1000,"end":2000}`,
		"no time":         `{"conversation_id":"card"}`,
		"backwards":       `{"conversation_id":"card","start":2000,"end":1000}`,
		"more than a day": `{"conversation_id":"card","start":1000,"end":87401}`,
		"another owner":   `{"conversation_id":"card","start":1000,"end":2000,"uid":"other"}`,
		"two questions":   `{"conversation_id":"card","start":1000,"end":2000}{}`,
	} {
		if code, _ := f.raw("owner", sessionPiecesPath, body); code != http.StatusUnprocessableEntity {
			t.Errorf("%s = %d", name, code)
		}
	}
	if code, _ := f.raw("", sessionPiecesPath, piecesWindow); code != http.StatusUnauthorized {
		t.Errorf("no owner = %d", code)
	}
}
