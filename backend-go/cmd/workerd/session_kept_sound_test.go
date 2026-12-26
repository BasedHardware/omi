package main

import (
	"context"
	"errors"
	"fmt"
	"math"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Hidden words have a copy of their sound, and the bucket deletes a copy by its age.

var errBucket = errors.New("unavailable")

// agedCopies is a bucket that has the audio of every upload. A new copy has the present time.
type agedCopies struct {
	made    map[session.IdempotencyKey]int   // Copies of hidden words, by their name.
	renewed []session.IdempotencyKey         // Those made again.
	gone    bool                             // It has no audio any more.
	down    bool                             // It answers nothing.
	refuses session.IdempotencyKey           // Never copied and never renewed.
	loses   bool                             // The next renewed copy is made, and nobody hears of it.
	unheard map[session.IdempotencyKey]int64 // Those copies.
	during  func()                           // Runs once while a copy is made.
}

func (c *agedCopies) Duplicate(_ context.Context, _ queue.Admitting, chunks []session.Chunk, key func(session.Chunk) session.IdempotencyKey) ([]session.ObjectRef, error) {
	if during := c.during; during != nil {
		c.during = nil
		during()
	}
	copies := make([]session.ObjectRef, len(chunks))
	for i, chunk := range chunks {
		if c.down || chunk.Key == c.refuses {
			return nil, errBucket
		}
		if c.gone {
			continue
		}
		if c.made == nil {
			c.made = map[session.IdempotencyKey]int{}
		}
		c.made[key(chunk)]++
		copies[i] = session.ObjectRef{URI: handoverURI("owner", key(chunk)), Generation: time.Now().UnixMicro()}
	}
	return copies, nil
}

func (c *agedCopies) Renew(_ context.Context, _ queue.Admitting, key session.IdempotencyKey, old session.ObjectRef) (session.ObjectRef, error) {
	if c.down || key == c.refuses {
		return session.ObjectRef{}, errBucket
	}
	if c.gone {
		return session.ObjectRef{}, nil
	}
	if generation, ok := c.unheard[key]; ok && generation != old.Generation {
		return session.ObjectRef{URI: old.URI, Generation: generation}, nil
	}
	c.renewed = append(c.renewed, key)
	generation := time.Now().UnixMicro()
	if c.loses {
		c.loses, c.unheard = false, map[session.IdempotencyKey]int64{key: generation}
		return session.ObjectRef{}, errBucket
	}
	return session.ObjectRef{URI: old.URI, Generation: generation}, nil
}

// bucket has the copies of the owner's hidden words.
func (f *handoverFixture) bucket() *agedCopies {
	f.t.Helper()
	copies, ok := f.gpu.store.HiddenSound.(*agedCopies)
	if !ok {
		f.t.Fatal("no bucket")
	}
	return copies
}

// after lets time pass for hidden words, their copies and the next look.
func (f *handoverFixture) after(passed time.Duration) {
	f.exec(fmt.Sprintf(`UPDATE hidden_speech SET object_generation=object_generation-%[1]d*1000000::bigint,hidden_at=hidden_at-interval '%[1]d seconds',
		hidden_until=hidden_until-interval '%[1]d seconds',sound_due_at=sound_due_at-interval '%[1]d seconds'`, int64(passed.Seconds())))
}

// keep is what the worker does every ten minutes.
func (f *handoverFixture) keep() (renewed, lost int) {
	f.t.Helper()
	renewed, lost, err := f.gpu.store.KeepHiddenSound(f.t.Context())
	if err != nil {
		f.t.Fatal(err)
	}
	return renewed, lost
}

// keepFailing is the same with a bucket that fails.
func (f *handoverFixture) keepFailing() (renewed, lost int) {
	f.t.Helper()
	renewed, lost, err := f.gpu.store.KeepHiddenSound(f.t.Context())
	if !errors.Is(err, errBucket) {
		f.t.Fatalf("%v", err)
	}
	return renewed, lost
}

// nextLook is in how many hours the worker looks again, and -1 when it does not.
func (f *handoverFixture) nextLook() float64 {
	f.t.Helper()
	return f.one("SELECT COALESCE(max(extract(epoch FROM sound_due_at-clock_timestamp()))/3600,-1) FROM hidden_speech")
}

// hidden is how many pieces have words that wait to be asked for.
func (f *handoverFixture) hidden() float64 {
	f.t.Helper()
	return f.one("SELECT count(*) FROM hidden_speech")
}

const oneDay = 24 * time.Hour

const oldestCopy = `SELECT COALESCE(max(extract(epoch FROM clock_timestamp())-object_generation/1000000.0)/86400,-1) FROM hidden_speech`

// hidden_until counts from the last deletion behind the words, and has a least wait that counts from the hiding.
func TestHowLongHiddenWordsCanBeBroughtBack(t *testing.T) {
	for name, tc := range map[string]struct {
		deleted any
		want    float64
	}{
		"just deleted":             {time.Now(), 30},
		"deleted ten days ago":     {time.Now().Add(-10 * oneDay), 20},
		"deleted sixteen days ago": {time.Now().Add(-16 * oneDay), 14},
		"deleted a year ago":       {time.Now().Add(-365 * oneDay), 14},
	} {
		t.Run(name, func(t *testing.T) {
			f := openPhoneFixture(t)
			if _, err := f.db.Raw.Doc("users/owner/deleted_conversations/gone").Set(t.Context(), map[string]any{
				"created_at": time.Unix(90, 0), "started_at": time.Unix(90, 0), "finished_at": time.Unix(140, 0),
				"deleted_at": tc.deleted, "client_device_id": "ios_01234567", "client_session_id": nil}); err != nil {
				t.Fatal(err)
			}
			f.send("", 100)
			f.publish()
			if days := f.one("SELECT extract(epoch FROM hidden_until-clock_timestamp())/86400 FROM hidden_speech WHERE hidden_by=ARRAY['gone']"); math.Abs(days-tc.want) > 0.1 {
				t.Fatalf("they wait %v days, want %v", days, tc.want)
			}
		})
	}
}

// However short the bucket's rule is, the sound of hidden words is there for the whole wait
// and no longer. Sound that nobody hid keeps its own age.
func TestTheSoundOfHiddenWordsOutlivesTheBucketsRule(t *testing.T) {
	for name, tc := range map[string]struct {
		until int64
		want  []string
	}{"wholly hidden": {140, []string{"A400. B400."}}, "partly hidden": {100, []string{"A400. B400.", "B100."}}} {
		t.Run(name, func(t *testing.T) {
			f := openPhoneFixture(t)
			f.erase(90, tc.until)
			f.send("", 100, 400)
			f.publish()
			f.exec("UPDATE hidden_speech SET hidden_until=clock_timestamp()+interval '30 days'")
			copies := f.bucket()
			if len(copies.made) != 1 {
				t.Fatalf("copies of %d pieces", len(copies.made))
			}
			for day := range 29 {
				f.keep()
				if age := f.one(oldestCopy); age < 0 || age >= 3.1 {
					t.Fatalf("day %d: the copy is %v days old", day, age)
				}
				f.after(oneDay + 10*time.Minute) // The worker looks every ten minutes.
			}
			f.after(oneDay)
			kept := len(copies.renewed)
			for range 7 {
				f.keep()
				f.after(oneDay + 10*time.Minute)
			}
			if age := f.one(oldestCopy); kept == 0 || len(copies.renewed) != kept || age < 7 {
				t.Fatalf("the wait is over after %d copies: %d more, and the last is %v days old", kept, len(copies.renewed)-kept, age)
			}
			if f.nextLook() != -1 {
				t.Fatal("the worker still looks at a copy whose wait is over")
			}
			// The words are not brought back any more, and nothing here erases them.
			f.allow()
			if got := f.show(80, 150); got != 0 || f.hidden() != 1 {
				t.Fatalf("%d shown, %v hidden", got, f.hidden())
			}
			f.publish()
			f.wantTexts(tc.want...)
		})
	}
}

// Words are hidden only together with their copy. Until it is made nobody sees them, and nothing is lost.
func TestWordsWaitForTheCopyOfTheirSound(t *testing.T) {
	f := openPhoneFixture(t)
	f.erase(90, 126)
	f.send("", 100, 112, 124)
	copies := f.bucket()
	if err := f.pool.QueryRow(t.Context(), "SELECT chunk_key FROM session_chunks WHERE capture_start_s=112").Scan(&copies.refuses); err != nil {
		t.Fatal(err)
	}
	for range 4 {
		f.pass(f.writer())
	}
	if f.hidden() != 0 || strings.Join(f.texts(), "") != "" || f.one("SELECT count(*) FROM session_chunks WHERE result IS NOT NULL") != 3 ||
		f.one("SELECT count(*) FROM sessions WHERE dirty_since IS NOT NULL") != 1 {
		t.Fatalf("%v hidden, shown %q", f.hidden(), f.texts())
	}
	copies.refuses = ""
	f.publish()
	f.wantTexts("B124.")
	if f.hidden() != 3 {
		t.Fatalf("%v hidden", f.hidden())
	}
	// Audio that the bucket no longer has does not keep the words back.
	copies.gone = true
	f.send("", 88)
	f.publish()
	f.allow()
	if f.one("SELECT count(*) FROM hidden_speech WHERE object_uri IS NULL AND sound_due_at IS NULL") != 1 {
		t.Fatal("words without sound are not hidden")
	}
	f.show(80, 150)
	f.publish()
	f.wantTexts("A88. B88. A100. B100. A112. B112. A124.", "B124.")
}

// An erasure of the account lists the owner's copies. A publication that would make one more waits.
func TestNoCopyIsMadeDuringAnErasure(t *testing.T) {
	f := openPhoneFixture(t)
	f.erase(90, 140)
	f.send("", 100)
	f.pass(f.writer())
	tx, err := f.pool.Begin(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	if _, err = tx.Exec(t.Context(), "SELECT pg_advisory_xact_lock("+pg.SessionPrivacyLockKey+")", "owner"); err != nil {
		t.Fatal(err)
	}
	failed := f.pass(f.writer())
	if err = tx.Rollback(t.Context()); err != nil {
		t.Fatal(err)
	}
	if len(failed) != 1 || !errors.Is(failed[0], queue.ErrDeferred) || len(f.bucket().made) != 0 {
		t.Fatalf("%v, %d copies", failed, len(f.bucket().made))
	}
	f.publish()
	if f.hidden() != 1 {
		t.Fatal("the words are not hidden after the erasure")
	}
}

// The person decides about their account. Everything else that is deleted leaves the hidden words for the command:
// they are no part of it.
func TestHiddenWordsGoOnlyWithTheAccount(t *testing.T) {
	for name, tc := range map[string]struct {
		erase func(f *handoverFixture) error
		left  float64
	}{
		"the account": {func(f *handoverFixture) error {
			_, err := f.pool.Exec(f.t.Context(), "INSERT INTO session_privacy_purges(uid,conversation_id) VALUES ('owner','')")
			return err
		}, 0},
		"the owner's queue": {func(f *handoverFixture) error { return f.gpu.queue.EraseQueue(f.t.Context(), "owner") }, 0},
		"their session": {func(f *handoverFixture) error {
			_, err := f.pool.Exec(f.t.Context(), "INSERT INTO session_privacy_purges(uid,conversation_id) SELECT uid,session_id FROM sessions")
			return err
		}, 1},
	} {
		t.Run(name, func(t *testing.T) {
			f := openPhoneFixture(t)
			f.erase(90, 100)
			f.send("", 100)
			f.publish()
			f.wantTexts("B100.")
			if err := tc.erase(f); err != nil {
				t.Fatal(err)
			}
			f.erasePurged()
			if pieces := f.one("SELECT count(*) FROM session_chunks"); pieces != 0 || f.hidden() != tc.left {
				t.Fatalf("%v pieces and %v hidden ones are left", pieces, f.hidden())
			}
		})
	}
}

// An owner with E2EE or cloud sync off has no sound in the bucket, and their words wait without it. A legal hold keeps
// both.
func TestRefusedStorageRemovesTheSoundOfHiddenWords(t *testing.T) {
	for name, purge := range map[string]bool{"an account that waits for its deletion": false, "E2EE": true, "cloud sync off": true} {
		t.Run(name, func(t *testing.T) {
			f := openPhoneFixture(t)
			f.erase(90, 140)
			f.send("", 100)
			f.publish()
			f.after(5 * oneDay)
			if err := f.privacy.Apply(t.Context(), sessionprivacy.Notice{UID: "owner", Revision: time.Unix(1234, 0),
				Refused: name != "cloud sync off", PurgeStaging: purge}); err != nil {
				t.Fatal(err)
			}
			if f.keep(); len(f.bucket().renewed) != 0 {
				t.Fatal("a copy of an owner who refuses storage was renewed")
			}
			var removed []string
			held := true
			erase := func() {
				t.Helper()
				for range 4 {
					if _, err := f.privacy.Purge(t.Context(), sessionprivacy.Eraser{
						Begin: func(context.Context, string) (bool, func(context.Context) error, error) {
							return held, func(context.Context) error { return nil }, nil
						},
						Verify: sessionPurger{queue: f.gpu.queue, docs: f.db.Store}.verify,
						Remove: func(_ context.Context, _, key string) error { removed = append(removed, key); return nil }}); err != nil {
						t.Fatal(err)
					}
				}
			}
			erase()
			if len(removed) != 0 || f.one("SELECT count(*) FROM hidden_speech WHERE object_uri IS NOT NULL") != 1 {
				t.Fatalf("removed %v under a legal hold", removed)
			}
			var waiting int64
			backlog, err := f.privacy.Backlog(t.Context())
			if err != nil {
				t.Fatal(err)
			}
			for _, row := range backlog {
				if row.Kind == "staging" && row.Reason == sessionprivacy.WaitHeld {
					waiting += row.Rows
				}
			}
			held = false
			f.exec("UPDATE hidden_speech SET sound_due_at=clock_timestamp()")
			f.exec("UPDATE session_chunks SET staging_purge_at=clock_timestamp() WHERE staging_purge_at IS NOT NULL")
			erase()
			var key string
			var sound bool
			if err := f.pool.QueryRow(t.Context(), "SELECT chunk_key,object_uri IS NOT NULL FROM hidden_speech").Scan(&key, &sound); err != nil {
				t.Fatal(err)
			}
			gone, want := slices.Contains(removed, key), int64(0)
			if purge {
				want = 2 // The upload's own audio waits too.
			}
			if gone != purge || sound == purge || waiting != want {
				t.Fatalf("removed %v, sound left %v, %d waited", gone, sound, waiting)
			}
			if err := f.privacy.Apply(t.Context(), sessionprivacy.Notice{UID: "owner", Revision: time.Unix(1235, 0)}); err != nil {
				t.Fatal(err)
			}
			f.allow()
			f.show(80, 150)
			f.publish()
			f.wantTexts("A100. B100.")
		})
	}
}

// The worker can stop after the bucket renewed a copy and before the row names it. The next look finds that copy,
// and so does the command.
func TestARenewedCopyThatNobodyHeardOfIsFound(t *testing.T) {
	for _, command := range []bool{false, true} {
		t.Run(fmt.Sprintf("command=%v", command), func(t *testing.T) {
			f := openPhoneFixture(t)
			f.erase(90, 140)
			f.send("", 100)
			f.publish()
			f.after(5 * oneDay)
			copies := f.bucket()
			copies.loses = true
			f.keepFailing()
			table := "hidden_speech"
			if command {
				f.allow()
				f.show(80, 150)
				table = "session_chunks"
			} else {
				f.after(time.Hour)
				f.keep()
			}
			for key, generation := range copies.unheard {
				if f.one(fmt.Sprintf("SELECT count(*) FROM %s WHERE chunk_key='%s' AND object_generation=%d", table, key, generation)) != 1 {
					t.Fatal("the row does not name the copy that is there")
				}
			}
			if len(copies.unheard) != 1 || len(copies.renewed) != 1 {
				t.Fatalf("%d unheard, %d renewed", len(copies.unheard), len(copies.renewed))
			}
		})
	}
}

// A bucket that fails is asked again within the hour. A copy that is gone is counted, and its words still come back.
func TestACopyThatCannotBeRenewed(t *testing.T) {
	f := openPhoneFixture(t)
	f.erase(90, 140)
	f.send("", 100)
	f.publish()
	f.after(5 * oneDay)
	copies := f.bucket()
	copies.down = true
	f.keepFailing()
	if wait := f.nextLook(); wait < 0.8 || wait > 1 {
		t.Fatalf("asked again after %v hours", wait)
	}
	f.after(time.Hour)
	copies.down, copies.gone = false, true
	if renewed, lost := f.keep(); renewed != 0 || lost != 1 || f.nextLook() != -1 {
		t.Fatalf("%d renewed, %d lost", renewed, lost)
	}
	f.allow()
	f.show(80, 150)
	f.publish()
	f.wantTexts("A100. B100.")
}

// A copy that the bucket refuses does not stop the others.
func TestACopyThatIsRefusedDoesNotStopTheOthers(t *testing.T) {
	f := openPhoneFixture(t)
	f.erase(90, 170)
	f.send("", 100, 112, 124)
	f.publish()
	f.after(5 * oneDay)
	if err := f.pool.QueryRow(t.Context(), "SELECT chunk_key FROM hidden_speech ORDER BY sound_due_at LIMIT 1").Scan(&f.bucket().refuses); err != nil {
		t.Fatal(err)
	}
	if renewed, lost := f.keepFailing(); renewed != 2 || lost != 0 {
		t.Fatalf("%d renewed, %d lost", renewed, lost)
	}
}

// The saver of playable audio gets a copy that is as fresh as that of an upload, however old it had become.
func TestShownSoundIsFreshForItsSave(t *testing.T) {
	f := openPhoneFixture(t)
	f.erase(90, 100)
	f.send("", 100)
	f.publish()
	f.after(2 * oneDay)
	f.allow()
	f.show(80, 150)
	f.publish()
	f.wantTexts("A100.", "B100.")
	for _, c := range f.unsaved() {
		if string(c.Key) == f.keyOf("returned") && time.Since(time.UnixMicro(c.Object.Generation)) < time.Hour {
			return
		}
	}
	t.Fatal("no fresh sound of the shown words")
}

// keyOf is the piece with a field in its metadata.
func (f *handoverFixture) keyOf(field string) (key string) {
	f.t.Helper()
	if err := f.pool.QueryRow(f.t.Context(), "SELECT chunk_key FROM session_chunks WHERE metadata ? $1", field).Scan(&key); err != nil {
		f.t.Fatal(err)
	}
	return key
}
