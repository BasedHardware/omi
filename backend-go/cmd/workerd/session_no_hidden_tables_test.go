package main

import (
	"bytes"
	"context"
	"encoding/json"
	"net/http"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
)

// Release creates the tables of hidden words by hand (migration 023), and a server from the same commit can be
// installed before that. These tests take the tables away.

func openWithoutHiddenTables(t *testing.T) *handoverFixture {
	t.Helper()
	f := openPhoneFixture(t)
	f.dropHiddenTables()
	return f
}

func (f *handoverFixture) dropHiddenTables() {
	f.exec("DROP TABLE hidden_speech,hidden_speech_deletions; DELETE FROM schema_sessionstore WHERE name='023_hidden_speech.sql'")
}

func (f *handoverFixture) makeHiddenTables() {
	f.t.Helper()
	if err := f.gpu.store.Migrate(f.t.Context(), sessionstore.HiddenSpeechFile); err != nil {
		f.t.Fatal(err)
	}
}

func (f *handoverFixture) wantReady() {
	f.t.Helper()
	for name, ready := range map[string]func(context.Context) error{
		"apid and workerd": sessionstore.New(f.pool, nil).Ready, "uploads": f.privacy.Ready, "cleanup": f.privacy.PurgeReady,
	} {
		if err := ready(f.t.Context()); err != nil {
			f.t.Fatalf("%s: %v", name, err)
		}
	}
	databaseURL := f.pool.Config().ConnString()
	lookup := func(key string) (string, bool) { return databaseURL, key == "DATABASE_URL" }
	for _, command := range []string{"migration-plan", "migrate-additive"} {
		var out bytes.Buffer
		if err := installSchema(f.t.Context(), command, lookup, &out); err != nil || out.String() != "current\n" {
			f.t.Fatalf("%s: %q %v", command, out.String(), err)
		}
	}
}

// Late sound of a deleted time is transcribed, shown and paid for, as before. When the tables are there, the running
// server begins to hide it.
func TestAServerWithoutTheTablesHidesNothing(t *testing.T) {
	f := openWithoutHiddenTables(t)
	f.wantReady()
	if tables := f.one("SELECT count(*) FROM pg_class WHERE relname LIKE 'hidden_speech%'"); tables != 0 {
		t.Fatal("an install made the tables")
	}
	f.gpu.deleted, f.gpu.deletedCheck = batchconv.SessionWriter{Docs: f.db.Store}, time.Minute
	f.admit()
	f.exec(`UPDATE session_chunks SET metadata=metadata||'{"client_device_id":"ios_01234567"}'::jsonb`)
	f.erase(90, 140)
	if got := f.metered(); got != 6 {
		t.Fatalf("shown words cost %v s, want 6", got)
	}
	f.makeHiddenTables()
	if got := f.metered(); got != 0 {
		t.Fatalf("hidden words cost %v s", got)
	}
	f.dropHiddenTables()
	f.exec("DELETE FROM session_chunks; DELETE FROM sessions")
	f.send("", 100)
	f.publish()
	f.wantTexts("A100. B100.")
	conversation := f.text("SELECT conversation_id FROM sessions")
	if got := f.deleteAnswer(conversation); got != http.StatusServiceUnavailable {
		t.Fatalf("the delete command answers %d, and would not be asked again", got)
	}
	if got := f.show(80, 150); got != 0 {
		t.Fatalf("the restore command shows %v", got)
	}
	if renewed, lost := f.keep(); renewed+lost != 0 {
		t.Fatalf("copies: %v renewed, %v lost", renewed, lost)
	}
	if ended := f.end(&endings{}); ended != 0 {
		t.Fatalf("%d waits ended", ended)
	}
	if until, sound, err := f.gpu.store.HiddenUntil(t.Context(), "owner", []string{conversation}, 80, 150); until != 0 || sound || err != nil {
		t.Fatalf("a recording waits until %d, sound %t: %v", until, sound, err)
	}
	f.waits(sessionprivacy.WaitPending)

	f.makeHiddenTables()
	f.wantReady()
	f.send("", 125)
	f.publish()
	f.wantTexts("A100. B100.")
	if f.hidden() != 1 {
		t.Fatalf("%v pieces hidden", f.hidden())
	}
	f.ownerDeletes(conversation)
}

// Until the tables are there Go writes late sound of a deleted time as before. For an account of the v3 builder that is
// a recording, and the builder hides its words: test_late_sound_from_go.py reads this file as Go wrote it.
func TestTheBuilderGetsLateSoundWithoutTheTables(t *testing.T) {
	f := openWithoutHiddenTables(t)
	f.erase(90, 140)
	f.send(`,"v3":true`, 100)
	f.publish()
	f.wantTexts("A100. B100.")
	docs, err := f.db.Raw.Collection("users/owner/conversations").Documents(t.Context()).GetAll()
	if err != nil || len(docs) != 1 {
		t.Fatalf("%d conversations: %v", len(docs), err)
	}
	written := map[string]any{}
	for field, value := range docs[0].Data() {
		switch at, isTime := value.(time.Time); {
		case strings.HasPrefix(field, "home_"): // Home's encrypted copy is new each time.
		case !isTime:
			written[field] = value
		case at.Unix() < 100000: // The others are times of this test run.
			written[field] = map[string]any{"at": float64(at.UnixMilli()) / 1000}
		}
	}
	delete(written, "transcript_segments")
	written["transcript"] = f.segments(docs[0].Data())
	got, err := json.MarshalIndent(written, "", "  ")
	if err != nil {
		t.Fatal(err)
	}
	want, err := os.ReadFile("testdata/late_sound_without_tables.json")
	if err != nil || !bytes.Equal(bytes.TrimSpace(want), got) {
		t.Fatalf("Go writes %s\n%v", got, err)
	}
}

// A shared conversation refuses more words, so they move to a session of their own.
func TestSoundMovesOnWithoutTheTables(t *testing.T) {
	f := openWithoutHiddenTables(t)
	f.send("", 148)
	f.publish()
	f.edit("visibility", "shared")
	f.erase(110, 126)
	f.send("", 124)
	f.publish()
	f.wantTexts("A124. B124.", "A148. B148.")
}

// A refusal of storage and the deletion of an account both reach the tables on their way.
func TestAnOwnerIsErasedWithoutTheTables(t *testing.T) {
	f := openWithoutHiddenTables(t)
	f.send("", 100)
	f.publish()
	for i, notice := range []sessionprivacy.Notice{{Refused: true, PurgeStaging: true}, {Refused: true, Deleting: true}} {
		notice.UID, notice.Revision = "owner", time.Unix(int64(1234+i), 0)
		if err := f.privacy.Apply(t.Context(), notice); err != nil {
			t.Fatal(err)
		}
	}
	f.exec("UPDATE session_privacy_purges SET fenced_at=now()-interval '1 day'")
	purger := sessionPurger{queue: f.gpu.queue, docs: f.db.Store}
	for range 6 {
		f.exec("UPDATE session_privacy_purges SET retry_at=clock_timestamp() WHERE finished_at IS NULL")
		if _, err := f.privacy.Purge(t.Context(), sessionprivacy.Eraser{Begin: noHold, Verify: purger.verify,
			Remove: func(context.Context, string, string) error { return nil }}); err != nil {
			t.Fatal(err)
		}
	}
	if left := f.one("SELECT count(*) FROM session_chunks"); left != 0 {
		t.Fatalf("%v chunks left", left)
	}
	f.exec("UPDATE session_privacy_refresh SET due_at=now()")
	if err := f.privacy.Refresh(t.Context(), f.db.Store); err != nil {
		t.Fatal("the look for lost notices:", err)
	}
}
