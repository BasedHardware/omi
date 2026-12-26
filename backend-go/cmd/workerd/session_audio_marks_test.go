package main

import (
	"context"
	"encoding/json"
	"fmt"
	"os"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type audioMark struct {
	UID     string    `json:"uid"`
	Session string    `json:"session"`
	At      time.Time `json:"at"`
}

// markSQL is one statement of the file that backend/scripts/mark_go_session_audio.py runs.
func markSQL(t *testing.T, name string) string {
	t.Helper()
	raw, err := os.ReadFile("../../internal/adapters/sessionstore/audio_marks.sql")
	if err != nil {
		t.Fatal(err)
	}
	_, rest, found := strings.Cut(string(raw), "-- name: "+name+"\n")
	if !found {
		t.Fatalf("no statement %q", name)
	}
	statement, _, _ := strings.Cut(rest, "-- name: ")
	return statement
}

// marks runs one statement with its JSON argument, as the script does, and returns each row as text.
func (f sessionAudioFixture) marks(name string, arg ...any) []string {
	f.t.Helper()
	args := make([]any, len(arg))
	for i, value := range arg {
		raw, err := json.Marshal(value)
		if err != nil {
			f.t.Fatal(err)
		}
		args[i] = string(raw)
	}
	rows, err := f.pool.Query(f.t.Context(), markSQL(f.t, name), args...)
	if err != nil {
		f.t.Fatal(err)
	}
	got, err := pgx.CollectRows(rows, func(r pgx.CollectableRow) (string, error) {
		values, rowErr := r.Values()
		return strings.TrimSuffix(fmt.Sprintln(values...), "\n"), rowErr
	})
	if err != nil {
		f.t.Fatal(err)
	}
	slices.Sort(got)
	return got
}

// owing is the count of "others", without the time that follows it.
func (f sessionAudioFixture) owing() []string {
	f.t.Helper()
	count, now, _ := strings.Cut(f.marks("others")[0], " ")
	if _, err := time.Parse("2006-01-02 15:04:05.999999-07", now); err != nil {
		f.t.Fatal(err)
	}
	return []string{count}
}

func (f sessionAudioFixture) want(name string, got []string, want ...string) {
	f.t.Helper()
	if !slices.Equal(got, want) {
		f.t.Fatalf("%s = %q, want %q", name, got, want)
	}
}

// saver is a worker with saving on. It records the sessions it asks Python to save.
func (f sessionAudioFixture) saver() (tick func(), sent *[]string) {
	sent = new([]string)
	runtime := &sessionRuntime{store: f.s, gpu: sessionGPU{queue: f.q}}
	runtime.audio = newAudioTasks(prometheus.NewRegistry(), func(_ context.Context, _ docstore.Live, target sessionstore.AudioTarget) error {
		*sent = append(*sent, target.ID)
		return nil
	})
	runtime.audio.on, f.s.Audio = true, runtime.audio
	return func() {
		f.t.Helper()
		if err := runtime.saveAudio(f.t.Context()); err != nil {
			f.t.Fatal(err)
		}
	}, sent
}

func TestAMarkIsAllAnOldRecordingNeedsToBeSaved(t *testing.T) {
	f := newSessionAudioFixture(t)
	f.seed("owner", "bss_a", "conv-a", 3) // Published before saving existed: it owes nothing, and no piece has a state.
	// The third piece is not published yet, so it is in neither list.
	f.exec("UPDATE session_chunks SET result_revision=9 WHERE capture_start_s=106")
	// The name every staged piece has (batchobjects). The list takes no other object for its audio.
	f.exec("UPDATE session_chunks SET object_uri='gs://bucket/owners/o/'||chunk_key||'/audio'")
	tick, sent := f.saver()
	tick()
	f.want("sent without a mark", *sent)
	f.want("owners", f.marks("owners"), "owner")
	unsaved := f.unsaved()
	f.want("list", f.marks("list", []string{"owner", "nobody"}), fmt.Sprint("owner bss_a conv-a false [", unsaved[0], "#7 ", unsaved[1], "#7]"))

	mark := []audioMark{{"owner", "bss_a", f.now}}
	f.want("poll", f.marks("poll", mark), "owner bss_a unmarked map[unsettled:2]")
	f.want("mark", f.marks("mark", mark), "owner bss_a")
	f.want("poll", f.marks("poll", mark), "owner bss_a waiting map[unsettled:2]")
	f.want("others", f.owing(), "1")
	f.want("list", f.marks("list", []string{"owner"}))
	tick()
	f.want("sent", *sent, "bss_a")
	f.want("poll", f.marks("poll", mark), "owner bss_a taken map[unsettled:2]")
	f.want("pieces Python is given", f.unsaved(), unsaved...)
	f.settle("saved", false, unsaved[0])
	f.settle("conflict", true, unsaved[1])
	f.want("poll", f.marks("poll", mark), "owner bss_a settled map[conflict:1 saved:1]")
	// A rerun of the same list finds nothing to do.
	f.want("mark", f.marks("mark", mark))
	tick()
	f.want("sent", *sent, "bss_a")
}

func TestMarksKeepTheOrderOfTheListAndUndoTakesBackOnlyUntakenOnes(t *testing.T) {
	f := newSessionAudioFixture(t)
	marks := make([]audioMark, 4)
	for i, id := range []string{"bss_c", "bss_a", "bss_d", "bss_b"} {
		f.seed("owner", id, "conv-"+id, 1)
		marks[i] = audioMark{"owner", id, f.now.Add(time.Duration(i) * time.Microsecond)}
	}
	f.seed("owner", "bss_new", "conv-new", 1)
	f.exec("UPDATE sessions SET audio_retry_at=$1 WHERE session_id='bss_new'", f.now) // Owed by itself.
	if got := f.marks("mark", marks); len(got) != 4 {
		t.Fatalf("marked %v", got)
	}
	taken, err := f.s.OverdueAudio(t.Context(), marks[1].At)
	if err != nil {
		t.Fatal(err)
	}
	ids := make([]string, len(taken))
	for i, target := range taken {
		ids[i] = target.ID
	}
	slices.Sort(ids)
	f.want("taken", ids, "bss_a", "bss_c", "bss_new")
	undo := append(slices.Clone(marks), audioMark{"owner", "bss_new", f.now})
	held := []string{"owner bss_a false", "owner bss_c false"} // Their saves may be running.
	f.want("undo", f.marks("undo", undo), held[0], "owner bss_b true", held[1], "owner bss_d true")
	f.want("undo", f.marks("undo", undo), held...)
	f.want("others", f.owing(), "3")
	f.want("poll", f.marks("poll", marks), "owner bss_a taken map[unsettled:1]", "owner bss_b unmarked map[unsettled:1]",
		"owner bss_c taken map[unsettled:1]", "owner bss_d unmarked map[unsettled:1]")
}

// "mark --first" runs while saving is off: its marks lie in January 2026, before every other.
func TestTheSaverTakesMarksOfOlderRecordingsBeforeWhatWaits(t *testing.T) {
	f := newSessionAudioFixture(t)
	front := time.Date(2026, 1, 21, 0, 0, 0, 0, time.UTC)
	for _, id := range []string{"bss_waits", "bss_late", "bss_soon", "bss_today", "bss_growing"} {
		f.seed("owner", id, "conv-"+id, 2)
	}
	f.exec("UPDATE sessions SET last_result_at=now()-interval '9 days' WHERE session_id<>'bss_today'")
	f.exec("UPDATE sessions SET audio_retry_at=now()-interval '4 days' WHERE session_id='bss_waits'")
	f.exec("UPDATE sessions SET audio_retry_at=now()-interval '1 hour' WHERE session_id='bss_today'")
	// Its newest piece has text that is not published yet.
	f.exec("UPDATE session_chunks SET result_revision=9 WHERE session_id='bss_growing' AND capture_start_s=104")
	marks := []audioMark{{"owner", "bss_soon", front}, {"owner", "bss_growing", front.Add(time.Millisecond)}, {"owner", "bss_late", front.Add(time.Hour)}}
	f.want("mark", f.marks("mark", marks), "owner bss_growing", "owner bss_late", "owner bss_soon")
	f.want("poll", f.marks("poll", marks[:1]), "owner bss_soon waiting map[unsettled:2]")

	// A quarter of a claim goes to the longest owed. The rest is for the last day, or theirs too when that is done.
	claim := func(limit int) (ids []string) {
		targets, err := f.s.ClaimAudio(t.Context(), f.now, limit)
		if err != nil {
			t.Fatal(err)
		}
		for _, target := range targets {
			ids = append(ids, target.ID)
		}
		slices.Sort(ids)
		return ids
	}
	f.want("first claim", claim(2), "bss_soon", "bss_today")
	f.want("second claim", claim(2), "bss_growing", "bss_late")
	f.want("third claim", claim(2), "bss_waits")

	// The saver gets the published piece only. Publishing the other one owes the next save.
	_, reply := f.call("owner", sessionAudioPath, `{"session":"bss_growing"}`)
	if len(reply.Chunks) != 1 {
		t.Fatalf("pieces of a growing recording: %v", reply)
	}
	saved := `{"session":"bss_growing","pieces":{"saved":["` + string(reply.Chunks[0].Key) + `"]},"finished":true}`
	if _, reply = f.call("owner", sessionAudioSavedPath, saved); !reply.Saved {
		t.Fatal("not settled")
	}
	f.want("poll", f.marks("poll", marks[1:2]), "owner bss_growing settled map[saved:1]")
	f.publish("bss_growing", 9)
	f.want("poll", f.marks("poll", marks[1:2]), "owner bss_growing renewed map[saved:1 unsettled:1]")
}

// The saver may end after 10 minutes with claims it has not looked at, or die. Those marks come back to their place.
func TestAMarkThatWasTakenAndNotSavedKeepsItsPlaceAndCanBeUndone(t *testing.T) {
	f := newSessionAudioFixture(t)
	front := time.Date(2026, 1, 21, 0, 0, 0, 0, time.UTC)
	marks := make([]audioMark, 12)
	for i := range marks {
		id := fmt.Sprintf("bss_%02d", i)
		f.seed("owner", id, "conv-"+id, 1)
		marks[i] = audioMark{"owner", id, front.Add(time.Duration(i) * time.Hour)}
	}
	f.seed("owner", "bss_waits", "conv-waits", 1)
	f.exec("UPDATE sessions SET last_result_at=now()-interval '9 days'")
	f.exec("UPDATE sessions SET audio_retry_at=now()-interval '4 days' WHERE session_id='bss_waits'")
	if got := f.marks("mark", marks); len(got) != len(marks) {
		t.Fatalf("marked %v", got)
	}
	claim := func(now time.Time, limit int) (ids []string) {
		targets, err := f.s.ClaimAudio(t.Context(), now, limit)
		if err != nil {
			t.Fatal(err)
		}
		for _, target := range targets {
			ids = append(ids, target.ID)
		}
		slices.Sort(ids)
		return ids
	}
	long := f.now.Add(-time.Hour) // This claim's lease has ended.
	f.want("first claim", claim(long, 4), "bss_00", "bss_01", "bss_02", "bss_03")
	f.want("poll", f.marks("poll", marks[3:5]), "owner bss_03 returned map[unsettled:1]", "owner bss_04 waiting map[unsettled:1]")
	f.want("claim after the lease", claim(f.now, 2), "bss_00", "bss_01")
	f.want("poll", f.marks("poll", marks[:1]), "owner bss_00 taken map[unsettled:1]")

	// Published again: the new piece owes a save by itself, which undo must not drop.
	f.exec("UPDATE session_chunks SET result_revision=9 WHERE session_id='bss_02'")
	f.publish("bss_02", 9)
	got := f.marks("undo", marks)
	if len(got) != 11 || got[0] != "owner bss_00 false" || got[1] != "owner bss_01 false" || got[2] != "owner bss_03 true" {
		t.Fatalf("undo = %q", got)
	}
	f.want("others", f.owing(), "4")
	f.exec("UPDATE sessions SET audio_retry_at=now()-interval '1 minute' WHERE audio_mark_at IS NOT NULL")
	f.want("undo after the lease", f.marks("undo", marks), "owner bss_00 true", "owner bss_01 true")
	f.want("what is owed without the marks", claim(f.now, 9), "bss_02", "bss_waits")
}

// A save that never finishes must not fill every claim.
func TestAMarkMovesBackWithEveryClaim(t *testing.T) {
	f := newSessionAudioFixture(t)
	front := time.Date(2026, 1, 21, 0, 0, 0, 0, time.UTC)
	f.seed("owner", "bss_fails", "conv-fails", 1)
	f.seed("owner", "bss_next", "conv-next", 1)
	f.exec("UPDATE sessions SET last_result_at=now()-interval '9 days'")
	f.marks("mark", []audioMark{{"owner", "bss_fails", front}, {"owner", "bss_next", front.Add(15 * time.Second)}})
	var got []string
	for i := range 4 {
		targets, err := f.s.ClaimAudio(t.Context(), f.now.Add(time.Duration(i)*time.Hour), 1)
		if err != nil || len(targets) != 1 {
			t.Fatal(targets, err)
		}
		got = append(got, targets[0].ID)
	}
	f.want("claims", got, "bss_fails", "bss_fails", "bss_next", "bss_fails")
}

// A save stops after 45 seconds and says it is finished with pieces left. Only the mark asked for the rest too.
func TestALongRecordingKeepsItsMarkUntilAllOfItIsSaved(t *testing.T) {
	f := newSessionAudioFixture(t)
	f.s.AudioPull = true
	front := time.Date(2026, 1, 21, 0, 0, 0, 0, time.UTC)
	f.seed("owner", "bss_long", "conv-long", 12)
	f.seed("owner", "bss_later", "conv-later", 1)
	f.exec("UPDATE sessions SET last_result_at=now()-interval '9 days'")
	marks := []audioMark{{"owner", "bss_long", front}, {"owner", "bss_later", front.Add(48 * time.Hour)}}
	f.want("mark", f.marks("mark", marks), "owner bss_later", "owner bss_long")
	save := func(second int) int {
		f.want("claim", f.claim(f.now.Add(time.Duration(second)*time.Second), 1), "bss_long")
		_, reply := f.call("owner", sessionAudioPath, `{"session":"bss_long"}`)
		done := `{"session":"bss_long","pieces":{"saved":["` + string(reply.Chunks[0].Key) + `"]},"finished":true}`
		if _, r := f.call("owner", sessionAudioSavedPath, done); !r.Saved {
			t.Fatal("not settled")
		}
		return len(reply.Chunks) - 1
	}
	// More saves than tries: each one settles something, so it never loses its place.
	for left := 11; left > 1; left-- {
		if got := save(12 - left); got != left {
			t.Fatalf("left = %d, want %d", got, left)
		}
	}
	f.want("poll", f.marks("poll", marks[:1]), "owner bss_long returned map[saved:10 unsettled:2]")
	f.want("undo", f.marks("undo", marks), "owner bss_later true", "owner bss_long true")
	f.want("claim after undo", f.claim(f.now.Add(time.Hour), 9))

	f.want("mark", f.marks("mark", marks[:1]), "owner bss_long")
	save(3601)
	if save(3602) != 0 {
		t.Fatal("pieces left")
	}
	f.want("poll", f.marks("poll", marks[:1]), "owner bss_long settled map[saved:12]")
	f.want("undo", f.marks("undo", marks[:1]))
}

// Marks of "mark --first" lie before everything. Saves that never finish must not keep out what a recording owes by itself.
func TestSavesThatNeverFinishLeaveRoomForWhatIsOwedByItself(t *testing.T) {
	f := newSessionAudioFixture(t)
	front := time.Date(2026, 1, 21, 0, 0, 0, 0, time.UTC)
	marks := make([]audioMark, 32)
	for i := range marks {
		id := fmt.Sprintf("bss_fails%02d", i)
		f.seed("owner", id, "conv-"+id, 1)
		marks[i] = audioMark{"owner", id, front.Add(time.Duration(i) * time.Second)}
	}
	f.seed("owner", "bss_waits", "conv-waits", 1)
	for i := range 60 { // These keep the three quarters for the last day busy.
		id := fmt.Sprintf("bss_new%02d", i)
		f.seed("owner", id, "conv-"+id, 1)
	}
	f.exec("UPDATE sessions SET last_result_at=now()-interval '9 days' WHERE session_id NOT LIKE 'bss_new%'")
	f.exec("UPDATE sessions SET audio_retry_at=now()-interval '4 days' WHERE session_id='bss_waits'")
	if got := f.marks("mark", marks); len(got) != len(marks) {
		t.Fatalf("marked %d", len(got))
	}
	for round := range 24 { // Eight tries of 32 marks, 16 a claim, are 16 rounds. One saver pod claims every 8 minutes.
		now := f.now.Add(time.Duration(round) * 8 * time.Minute)
		f.exec("UPDATE sessions SET last_result_at=$1,audio_retry_at=$1 WHERE session_id LIKE 'bss_new%'", now.Add(-time.Minute))
		if slices.Contains(f.claim(now, 64), "bss_waits") {
			if round < 8 {
				t.Fatalf("claimed in round %d: the marks lost their place too early", round)
			}
			// A mark that is taken back and set again starts anew.
			f.exec("UPDATE sessions SET audio_retry_at=now()-interval '1 minute' WHERE audio_mark_at IS NOT NULL")
			f.want("undo", f.marks("undo", marks[:1]), "owner bss_fails00 true")
			f.want("mark", f.marks("mark", marks[:1]), "owner bss_fails00")
			f.exec("UPDATE sessions SET audio_retry_at=now()-interval '4 days' WHERE session_id='bss_waits'")
			f.exec("UPDATE sessions SET audio_retry_at=NULL WHERE session_id LIKE 'bss_new%'")
			f.want("claim", f.claim(f.now, 1), "bss_fails00")
			f.want("claim after its lease", f.claim(f.now.Add(sessionstore.AudioRetry+time.Minute), 1), "bss_fails00")
			return
		}
	}
	t.Fatal("32 marks whose saves never finish hold every older place")
}

func TestOnlyAPublishedRecordingThatOwesNothingIsMarked(t *testing.T) {
	f := newSessionAudioFixture(t)
	var marks []audioMark
	var owners []string
	for name, change := range map[string]string{
		"deleted":     "UPDATE sessions SET deleted_at=now() WHERE uid='deleted'",
		"unpublished": "UPDATE sessions SET flushed=0,dirty_since=now() WHERE uid='unpublished'",
		"unbound":     "UPDATE sessions SET conversation_id=NULL WHERE uid='unbound'",
		"record":      "UPDATE sessions SET kind='native_record' WHERE uid='record'",
		"owed":        "UPDATE sessions SET audio_retry_at=now()+interval '9 minutes' WHERE uid='owed'",
		"saved":       "UPDATE session_chunks SET audio_state='saved' WHERE uid='saved'",
		"missing":     "UPDATE session_chunks SET audio_state='staged_missing' WHERE uid='missing'",
		"silent":      "UPDATE session_chunks SET result=NULL WHERE uid='silent'",
		"refused":     "INSERT INTO session_owner_privacy(uid,revision,generation,memo_token,refused,deleting) VALUES ('refused',now(),1,'t',true,false)",
		"leaving":     "INSERT INTO session_owner_privacy(uid,revision,generation,memo_token,refused,deleting) VALUES ('leaving',now(),1,'t',true,true)",
	} {
		f.seed(name, "bss_"+name, "conv-"+name, 1)
		f.exec(change)
		marks, owners = append(marks, audioMark{name, "bss_" + name, f.now}), append(owners, name)
	}
	f.want("list", f.marks("list", owners))
	f.want("mark", f.marks("mark", append(marks, audioMark{"nobody", "bss_nobody", f.now})))
	f.want("others", f.owing(), "1")
}

// Switching storage off makes pieces due for erasure. Switching it on again does not take that back.
func TestARecordingWithAPieceDueForErasureOrErasedIsNotMarked(t *testing.T) {
	f := newSessionAudioFixture(t)
	for name, change := range map[string]string{
		"due":    "staging_purge_at=now()+interval '1 day'",
		"erased": "object_uri=NULL,object_generation=NULL",
	} {
		f.seed(name, "bss_"+name, "conv-"+name, 2)
		f.exec("UPDATE session_chunks SET object_uri='gs://bucket/owners/o/'||chunk_key||'/audio' WHERE uid=$1", name)
		mark := []audioMark{{name, "bss_" + name, f.now}}
		f.exec("UPDATE session_chunks SET "+change+" WHERE uid=$1 AND capture_start_s=(SELECT min(capture_start_s) FROM session_chunks WHERE uid=$1)", name)
		if got := f.marks("list", []string{name}); len(got) != 1 || !strings.HasPrefix(got[0], name+" bss_"+name+" conv-"+name+" true [") {
			t.Fatalf("list = %q", got)
		}
		f.want("mark", f.marks("mark", mark))
	}
}

// The mark waits for days. Meanwhile the owner switches storage off and on again, before staging is cleaned up.
func TestAMarkBringsNoAudioThatIsDueForErasure(t *testing.T) {
	f := newSessionAudioFixture(t)
	f.seed("owner", "bss_a", "conv-a", 2)
	f.seed("other", "bss_b", "conv-b", 1)
	marks := []audioMark{{"owner", "bss_a", f.now}, {"other", "bss_b", f.now}}
	f.want("mark", f.marks("mark", marks), "other bss_b", "owner bss_a")
	f.want("erasing", f.marks("erasing", marks))
	for i, refused := range []bool{true, false} {
		notice := sessionprivacy.Notice{UID: "owner", Revision: f.now.Add(time.Duration(i) * time.Minute), Refused: refused, PurgeStaging: refused}
		if err := sessionprivacy.New(f.pool).Apply(t.Context(), notice); err != nil {
			t.Fatal(err)
		}
		f.want("erasing", f.marks("erasing", marks), "owner bss_a")
	}
	audio := func(uid, id string) (uris []string) {
		_, reply := f.call(uid, sessionAudioPath, `{"session":"`+id+`"}`)
		for _, chunk := range reply.Chunks {
			uris = append(uris, chunk.Audio)
		}
		return uris
	}
	f.want("audio of a piece due for erasure", audio("owner", "bss_a"))
	f.want("audio of another owner", audio("other", "bss_b"), "gs://bucket/bss_b1#7")
	f.exec("UPDATE session_chunks SET staging_purge_at=NULL,object_uri=NULL,object_generation=NULL WHERE uid='owner'")
	f.want("erasing once erased", f.marks("erasing", marks), "owner bss_a")
}

// Its pieces are not due for erasure: the refusal can arrive without that, and undo must find it all the same.
func TestAMarkOfAnOwnerWithStorageOffIsErasing(t *testing.T) {
	f := newSessionAudioFixture(t)
	marks := []audioMark{}
	for _, uid := range []string{"allowed", "leaving", "refused"} {
		f.seed(uid, "bss_"+uid, "conv-"+uid, 1)
		marks = append(marks, audioMark{uid, "bss_" + uid, f.now})
	}
	f.want("mark", f.marks("mark", marks), "allowed bss_allowed", "leaving bss_leaving", "refused bss_refused")
	f.exec(`INSERT INTO session_owner_privacy(uid,revision,generation,memo_token,refused,deleting)
		VALUES ('allowed',now(),1,'t',false,false),('leaving',now(),1,'t',true,true),('refused',now(),1,'t',true,false)`)
	f.want("erasing", f.marks("erasing", marks), "leaving bss_leaving", "refused bss_refused")
}

func TestARecordingDeletedAfterItsMarkIsNotSaved(t *testing.T) {
	f := newSessionAudioFixture(t)
	f.seed("owner", "bss_a", "conv-a", 1)
	f.seed("owner", "bss_b", "conv-b", 1)
	tick, sent := f.saver()
	mark := []audioMark{{"owner", "bss_a", f.now}}
	f.want("mark", f.marks("mark", mark), "owner bss_a")
	f.exec("UPDATE sessions SET deleted_at=now() WHERE session_id='bss_a'")
	tick()
	f.want("sent", *sent)
	f.want("poll", f.marks("poll", mark), "owner bss_a gone map[unsettled:1]")
	// Deleted once the save was asked for: Python is given nothing, and its late answer changes nothing.
	mark[0].Session = "bss_b"
	f.want("mark", f.marks("mark", mark), "owner bss_b")
	tick()
	f.want("sent", *sent, "bss_b")
	f.exec("UPDATE sessions SET deleted_at=now() WHERE session_id='bss_b'")
	if _, reply := f.call("owner", sessionAudioPath, `{"session":"bss_b"}`); !reply.Gone || len(reply.Chunks) != 0 {
		t.Fatalf("a deleted recording is listed: %v", reply)
	}
	if _, reply := f.call("owner", sessionAudioSavedPath, `{"session":"bss_b","pieces":{},"finished":true}`); reply.Saved {
		t.Fatal("a save of a deleted recording was acknowledged")
	}
}

// 299 is the most the script keeps open. A new recording is asked for when it is published, whatever waits.
func TestANewRecordingIsAskedForBeforeWaitingMarks(t *testing.T) {
	f := newSessionAudioFixture(t)
	marks := make([]audioMark, 299)
	for i := range marks {
		id := fmt.Sprintf("bss_old%03d", i)
		f.seed("owner", id, "conv-"+id, 1)
		marks[i] = audioMark{"owner", id, f.now.Add(time.Duration(i) * time.Microsecond)}
	}
	f.seed("owner", "bss_a", "conv-a", 1)
	tick, sent := f.saver()
	if got := f.marks("mark", marks); len(got) != len(marks) {
		t.Fatalf("marked %d", len(got))
	}
	f.publish("bss_a", 4)
	f.want("sent", *sent, "bss_a")
	// All marks fit in one pass, with room for repeated requests of new recordings.
	tick()
	if len(*sent) != 1+len(marks) {
		t.Fatalf("one pass asked for %d", len(*sent)-1)
	}
}
