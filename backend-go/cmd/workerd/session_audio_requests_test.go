package main

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"slices"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

// deletionRequests stands in for what is kept of each request: "owner/upload handle".
type deletionRequests struct {
	kept  []string
	about [][]string // The handles of each question.
}

func (d *deletionRequests) Asked(_ context.Context, _ sessionstore.RowReader, uid string, handles []string) (bool, error) {
	slices.Sort(handles)
	d.about = append(d.about, handles)
	return slices.ContainsFunc(handles, func(handle string) bool { return slices.Contains(d.kept, uid+"/"+handle) }), nil
}

// another is a second process beside f.s.
func (f sessionAudioFixture) another() *sessionstore.Store {
	s := sessionstore.New(f.pool, f.q)
	s.DeletionRequests = f.requests
	return s
}

// audioState is what is recorded for the first piece of bss_a.
func (f sessionAudioFixture) audioState() (state string) {
	f.t.Helper()
	if err := f.pool.QueryRow(f.t.Context(), `SELECT COALESCE(audio_state,'') FROM session_chunks WHERE session_id='bss_a' AND capture_start_s=102`).Scan(&state); err != nil {
		f.t.Fatal(err)
	}
	return state
}

// refusesAudio fails unless bss_a is neither listed nor recorded.
func (f sessionAudioFixture) refusesAudio(key string) {
	f.t.Helper()
	if code, reply := f.call("owner", sessionAudioPath, `{"session":"bss_a"}`); code != http.StatusOK || !reply.Gone || len(reply.Chunks) != 0 {
		f.t.Fatalf("list = %d %v", code, reply)
	}
	body, err := json.Marshal(map[string]any{"session": "bss_a", "pieces": map[string][]string{"saved": {key}}, "finished": true})
	if err != nil {
		f.t.Fatal(err)
	}
	if code, reply := f.call("owner", sessionAudioSavedPath, string(body)); code != http.StatusOK || reply.Saved || f.audioState() != "" {
		f.t.Fatalf("settle = %d %v, recorded %q", code, reply, f.audioState())
	}
}

// One piece of an upload that its owner asked to delete keeps the whole recording out, whatever the piece holds.
func TestNoAudioIsSavedOfARecordingWithAnUploadItsOwnerAskedToDelete(t *testing.T) {
	for name, change := range map[string]string{
		"asked":                 `metadata=metadata||'{"owner_delete_asked":["up_a"]}'`,
		"stopped":               `metadata=metadata||'{"owner_cancelled":true}'`,
		"stopped, sent again":   `metadata=metadata||'{"owner_cancelled_before":["up_a"]}'`,
		"of no upload":          `upload_ids='{}'`,
		"asked, silent":         `metadata=metadata||'{"owner_delete_asked":["up_a"]}',result='{"audio_seconds":2,"speech_seconds":0,"words":[]}'`,
		"asked, of two uploads": `metadata=metadata||'{"owner_delete_asked":["up_a"]}',upload_ids='{up_a,up_b}'`,
		"asked, failed":         `metadata=metadata||'{"owner_delete_asked":["up_a"]}',state='failed'`,
	} {
		t.Run(name, func(t *testing.T) {
			s := newListedSaver(t)
			f := s.sessionAudioFixture
			f.seed("owner", "bss_a", "conv-a", 2)
			f.seed("owner", "bss_b", "conv-b", 1)
			f.exec("UPDATE sessions SET audio_retry_at=now()-interval '1 minute'")
			replaceAudioFile(t, s.list.path, audioFile(s.now, audioEntry("u", "other-owner")))
			keys := f.unsaved()
			f.exec("UPDATE session_chunks SET " + change + " WHERE session_id='bss_a' AND capture_start_s=104")
			if got := s.claim(8, http.StatusOK); !slices.Equal(got, []string{"bss_b"}) {
				t.Fatalf("handed out %v", got)
			}
			if f.slot() != nil {
				t.Fatal("a recording that may not be saved still owes a save")
			}
			f.refusesAudio(keys[0])
			if len(f.requests.about) != 1 {
				t.Fatalf("asked %v, want only the list before the mark", f.requests.about)
			}
		})
	}
}

// A mark can be missing: the request can have come before its piece. What is kept of the request itself decides.
func TestAudioIsAskedAboutByTheHandlesOfAllItsUploads(t *testing.T) {
	f := newSessionAudioFixture(t)
	f.seed("owner", "bss_a", "conv-a", 2)
	keys := f.unsaved()
	f.exec("UPDATE session_chunks SET upload_ids='{up_a,up_c}',state='failed' WHERE capture_start_s=104")
	f.exec("UPDATE session_chunks SET upload_ids='{up_b}' WHERE capture_start_s=102")
	f.requests.kept = []string{"other/up_c", "owner/up_d"}
	f.settle("no_words", false, keys[1])
	f.requests.kept = append(f.requests.kept, "owner/up_c")
	f.exec("UPDATE sessions SET audio_retry_at=now()")
	f.refusesAudio(keys[0])
	if f.slot() != nil {
		t.Fatal("it would be handed out again")
	}
	for _, asked := range f.requests.about[1:] {
		if !slices.Equal(asked, []string{"up_a", "up_b", "up_c"}) {
			t.Fatalf("asked about %v", asked)
		}
	}
	if len(f.requests.about) != 4 {
		t.Fatalf("asked %d times, want once for each list and each settle", len(f.requests.about))
	}
}

// A request that is being stored when the save commits comes first.
func TestASettleWaitsForARequestAndSeesIt(t *testing.T) {
	f := newSessionAudioFixture(t)
	f.seed("owner", "bss_a", "conv-a", 1)
	key := f.unsaved()[0]
	tx, err := f.pool.Begin(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if rollbackErr := tx.Rollback(context.WithoutCancel(t.Context())); rollbackErr != nil && !errors.Is(rollbackErr, pgx.ErrTxClosed) {
			t.Error(rollbackErr)
		}
	}()
	if _, err = tx.Exec(t.Context(), "SELECT pg_advisory_xact_lock("+pg.SessionPrivacyLockKey+")", "owner"); err != nil {
		t.Fatal(err)
	}
	done := make(chan struct{})
	go func() {
		defer close(done)
		code, reply := f.call("owner", sessionAudioSavedPath, `{"session":"bss_a","pieces":{"saved":["`+key+`"]},"finished":true}`)
		if code != http.StatusOK || reply.Saved {
			t.Errorf("settle = %d %v", code, reply)
		}
	}()
	for waiting := false; !waiting; time.Sleep(5 * time.Millisecond) {
		select {
		case <-done:
			t.Fatal("the settle did not wait")
		default:
		}
		if err = f.pool.QueryRow(t.Context(), `SELECT EXISTS (SELECT FROM pg_locks WHERE locktype='advisory' AND NOT granted
			AND database=(SELECT oid FROM pg_database WHERE datname=current_database()))`).Scan(&waiting); err != nil {
			t.Fatal(err)
		}
	}
	if _, err = tx.Exec(t.Context(), `UPDATE session_chunks SET metadata=metadata||'{"owner_delete_asked":["up_a"]}'`); err != nil {
		t.Fatal(err)
	}
	if err = tx.Commit(t.Context()); err != nil {
		t.Fatal(err)
	}
	<-done
	if state := f.audioState(); state != "" {
		t.Fatalf("recorded %q", state)
	}
}

func TestNoAudioIsHandedOutWithoutAReaderOfDeletionRequests(t *testing.T) {
	s := newListedSaver(t)
	f := s.sessionAudioFixture
	replaceAudioFile(t, s.list.path, audioFile(s.now, audioEntry("u", "other-owner")))
	f.seed("owner", "bss_a", "conv-a", 1)
	f.exec("UPDATE sessions SET audio_retry_at=now()-interval '1 minute'")
	key, sent := f.unsaved()[0], f.offers()
	f.s.DeletionRequests, f.s.AudioPull = nil, false
	if got, err := f.s.OverdueAudio(t.Context(), time.Now()); err == nil || got != nil {
		t.Fatal(got, err)
	}
	s.claim(8, http.StatusServiceUnavailable)
	if code, _ := f.call("owner", sessionAudioPath, `{"session":"bss_a"}`); code != http.StatusServiceUnavailable {
		t.Fatalf("list = %d", code)
	}
	f.publish("bss_a", 4)
	if len(*sent) != 0 || f.slot() == nil {
		t.Fatalf("asked for %v, owed %v", *sent, f.slot())
	}
	f.settle("saved", false, key) // Sound that a phone sent again is no save of ours. The marks alone speak against it.
}

// The debt is written with the record: a save that dies after it is followed by one that looks again.
func TestAnUnfinishedSettleOwesAnotherSave(t *testing.T) {
	f := newSessionAudioFixture(t)
	f.seed("owner", "bss_a", "conv-a", 1)
	key := f.unsaved()[0]
	f.settle("saved", false)
	if f.slot() != nil {
		t.Fatal("a question alone owes a save")
	}
	f.settle("saved", false, key)
	owed := f.slot()
	if owed == nil || time.Until(*owed) > sessionstore.AudioRetry || time.Until(*owed) < sessionstore.AudioRetry-time.Minute {
		t.Fatalf("owed %v", owed)
	}
	earlier := f.now.Add(time.Minute)
	f.exec("UPDATE sessions SET audio_retry_at=$1", earlier)
	f.settle("saved", false, key)
	if owed = f.slot(); owed == nil || !owed.Equal(earlier) {
		t.Fatalf("moved to %v", owed)
	}
	f.settle("saved", true, key)
	if f.slot() != nil {
		t.Fatal("a finished save still owes one")
	}
}

// Pieces that can have stored audio are listed when a save asks for them, whether or not their staged copy is still there.
func TestSavedPiecesAreListedOnRequest(t *testing.T) {
	f := newSessionAudioFixture(t)
	f.seed("owner", "bss_a", "conv-a", 4)
	keys := f.unsaved()
	f.settle("saved", false, keys[0])
	f.settle("no_words", false, keys[1])
	f.settle("staged_missing", false, keys[2])
	f.exec("UPDATE session_chunks SET object_uri=NULL,object_generation=NULL WHERE chunk_key IN ($1,$2)", keys[0], keys[2])
	if left := f.unsaved(); !slices.Equal(left, keys[3:]) {
		t.Fatalf("unsaved = %v", left)
	}
	code, reply := f.call("owner", sessionAudioPath, `{"session":"bss_a","saved":true}`)
	if code != http.StatusOK || len(reply.Chunks) != 3 {
		t.Fatalf("list = %d %v", code, reply)
	}
	for _, chunk := range reply.Chunks {
		key := string(chunk.Key)
		if chunk.Saved != (key == keys[0]) || (chunk.Audio == "") != (key != keys[3]) || key == keys[1] {
			t.Fatalf("chunk = %+v", chunk)
		}
	}
}

// What a save wrote for a piece that nobody recorded is erased later. A piece that was recorded has to be told apart from
// it, whatever happened to its session since.
func TestARecordedPieceIsNamedWhateverHappenedToItsSession(t *testing.T) {
	s := newListedSaver(t)
	f := s.sessionAudioFixture
	f.seed("owner", "bss_a", "conv-a", 3)
	replaceAudioFile(t, s.list.path, audioFile(s.now, audioEntry("u", "other-owner")))
	keys := f.unsaved()
	f.settle("saved", false, keys[0])
	f.settle("conflict", false, keys[1])
	body, err := json.Marshal(map[string]any{"session": "bss_a", "keys": keys})
	if err != nil {
		t.Fatal(err)
	}
	check := func(when, uid string, want []string) {
		t.Helper()
		code, reply := f.call(uid, sessionAudioOwnedPath, string(body))
		if code != http.StatusOK || reply.Recorded == nil || !slices.Equal(reply.Recorded, want) { // No list is no answer.
			t.Fatalf("%s: recorded = %d %v, want %v", when, code, reply.Recorded, want)
		}
	}
	check("saved", "owner", keys[:1])
	check("of another owner", "other", nil)
	replaceAudioFile(t, s.list.path, audioFile(s.now, audioEntry("u", "owner")))
	check("left out", "owner", keys[:1])
	f.requests.kept = append(f.requests.kept, "owner/up_a")
	check("asked to delete", "owner", keys[:1])
	f.exec("UPDATE sessions SET deleted_at=now() WHERE session_id='bss_a'")
	check("deleted", "owner", keys[:1])
}
