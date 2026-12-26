package main

import (
	"context"
	"errors"
	"net/http"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestAudioRenewalOnlyTakesWhatWaitsForAReason(t *testing.T) {
	for name, tc := range map[string]struct {
		received, copied time.Duration
		change           string
		hold             bool
		listed           bool
		want             string
	}{
		"due":                                 {received: 12 * day, copied: 12 * day, want: "renewed 1, ok"},
		"cards could not be read":             {received: 12 * day, copied: 12 * day, change: "UPDATE sessions SET audio_wait='cards_unread'", want: "renewed 1, ok"},
		"a later renewal":                     {received: 22 * day, copied: 11 * day, want: "renewed 1, ok"},
		"the last renewal, early":             {received: 30*day + time.Hour, copied: 8 * day, want: "renewed 1, ok"},
		"copied lately":                       {received: 12 * day, copied: 10 * day, want: "ok"},
		"had its last renewal":                {received: 30*day + 12*time.Hour, copied: 12 * time.Hour, want: "ok"},
		"too old for any renewal":             {received: 31 * day, copied: 11 * day, want: "ok"},
		"only owed, saving is off":            {received: 12 * day, copied: 12 * day, change: "UPDATE sessions SET audio_wait=NULL", want: "ok"},
		"the piece was never waited for":      {received: 12 * day, copied: 12 * day, change: "UPDATE session_chunks SET audio_wait=NULL", want: "ok"},
		"another reason":                      {received: 12 * day, copied: 12 * day, change: "UPDATE sessions SET audio_wait='saving_off'", want: "ok"},
		"another reason on the piece":         {received: 12 * day, copied: 12 * day, change: "UPDATE session_chunks SET audio_wait='saving_off'", want: "ok"},
		"nothing owed":                        {received: 12 * day, copied: 12 * day, change: "UPDATE sessions SET audio_retry_at=NULL", want: "ok"},
		"saved":                               {received: 12 * day, copied: 12 * day, change: "UPDATE session_chunks SET audio_state='saved'", want: "ok"},
		"judged once: cloud sync off":         {received: 12 * day, copied: 12 * day, change: "UPDATE session_chunks SET audio_state='row_sync_off'", want: "ok"},
		"judged once: hidden":                 {received: 12 * day, copied: 12 * day, change: "UPDATE session_chunks SET audio_state='no_retained_text'", want: "ok"},
		"the recording was deleted":           {received: 12 * day, copied: 12 * day, change: "UPDATE sessions SET deleted_at=now()", want: "ok"},
		"due for erasure":                     {received: 12 * day, copied: 12 * day, change: "UPDATE session_chunks SET staging_purge_at=now()", want: "ok"},
		"due for erasure if refused":          {received: 12 * day, copied: 12 * day, change: "UPDATE session_chunks SET staging_purge_if_refused_at=now()", want: "ok"},
		"another kind of recording":           {received: 12 * day, copied: 12 * day, change: "UPDATE sessions SET kind='wal'", want: "ok"},
		"the account is on the list":          {received: 12 * day, copied: 12 * day, listed: true, want: "excluded 1, ok"},
		"the bucket keeps it under a hold":    {received: 12 * day, copied: 12 * day, hold: true, want: "held 1, ok"},
		"the bucket has removed it":           {received: 12 * day, copied: 12 * day, change: "gone", want: "gone 1, ok"},
		"another upload has replaced it":      {received: 12 * day, copied: 12 * day, change: "replaced", want: "gone 1, ok"},
		"the piece holds another object name": {received: 12 * day, copied: 12 * day, change: "UPDATE session_chunks SET object_uri='gs://bucket/elsewhere'", want: "error 1, ok, failed"},
	} {
		t.Run(name, func(t *testing.T) {
			f := newRenewalFixture(t)
			f.waits("owner", "bss_a", 1, tc.received, tc.copied)
			object := f.names("bss_a")[0]
			switch tc.change {
			case "":
			case "gone":
				delete(f.bucket.versions, object)
			case "replaced":
				f.bucket.put(object, f.now.Add(-day))
			default:
				f.exec(tc.change)
			}
			if tc.hold {
				f.bucket.current(object).EventBasedHold = true
			}
			if tc.listed {
				f.secrets["list"] = renewalList(f.now, "aa", "owner", "zz")
			}
			before := f.recorded()
			if got := f.run(); got != tc.want {
				t.Fatalf("pass said %q, want %q", got, tc.want)
			}
			renewed := strings.HasPrefix(tc.want, "renewed")
			if (f.recorded() != before) != renewed || (f.bucket.rewrites == 1) != renewed {
				t.Fatalf("generation %d, before %d, after %d copies", f.recorded(), before, f.bucket.rewrites)
			}
			if !renewed {
				return
			}
			if current := f.bucket.current(object); current.Generation != f.recorded() || current.StorageClass != "STANDARD" || current.ContentType == "" {
				t.Fatalf("the row names %d and the bucket holds %+v", f.recorded(), current)
			}
			// It is not due again, and a new save finds the new copy.
			f.at(f.now)
			if got := f.run(); got != "ok" {
				t.Fatalf("second pass said %q", got)
			}
			if _, reply := f.call("owner", sessionAudioPath, `{"session":"bss_a"}`); len(reply.Chunks) != 1 || !strings.HasSuffix(reply.Chunks[0].Audio, "#"+strconv.FormatInt(f.recorded(), 10)) {
				t.Fatalf("the saver is told %+v", reply.Chunks)
			}
		})
	}
}

// A recording that waits for ever is renewed three times. Its last copy is gone 45 days after the sound arrived.
func TestAudioRenewalEnds(t *testing.T) {
	f := newRenewalFixture(t)
	f.waits("owner", "bss_a", 1, 0, 0)
	arrived := f.now
	written, last := 0, arrived
	for elapsed := time.Duration(0); elapsed < 60*day; elapsed += time.Hour {
		f.at(arrived.Add(elapsed))
		said := f.run()
		if strings.HasPrefix(said, "renewed") {
			written, last = written+1, f.now
		}
		if f.now.Sub(last) > 14*day {
			break // The bucket removes the copy now.
		}
		if ended := metricValue(t, f.renewal.ended); (ended == 1) != (elapsed >= 31*day) {
			t.Fatalf("after %v: %v past the last renewal", elapsed, ended)
		}
	}
	if kept := last.Add(14 * day).Sub(arrived); written != 3 || kept > 45*day || kept < 43*day {
		t.Fatalf("%d renewals keep the sound for %v", written, kept)
	}
	if metricValue(t, f.renewal.ended) != 0 {
		t.Fatal("a copy the bucket has removed still asks for a person")
	}
}

// Whatever a person does to the recording, before the copy or while it is written, no version stays.
func TestDeletionWinsOverAudioRenewal(t *testing.T) {
	for name, remove := range map[string]func(context.Context, *renewalFixture) error{
		"conversation": func(ctx context.Context, f *renewalFixture) error {
			return f.privacy.EnqueueConversation(ctx, "owner", "conv-bss_a")
		},
		"account": func(ctx context.Context, f *renewalFixture) error {
			return f.privacy.Apply(ctx, sessionprivacy.Notice{UID: "owner", Revision: time.Unix(1234, 0), Refused: true, Deleting: true})
		},
		"end-to-end encryption": func(ctx context.Context, f *renewalFixture) error {
			return f.privacy.Apply(ctx, sessionprivacy.Notice{UID: "owner", Revision: time.Unix(1234, 0), Refused: true, PurgeStaging: true})
		},
		"cloud sync off": func(ctx context.Context, f *renewalFixture) error {
			return f.privacy.Apply(ctx, sessionprivacy.Notice{UID: "owner", Revision: time.Unix(1234, 0), PurgeStaging: true})
		},
	} {
		t.Run(name+" before", func(t *testing.T) {
			f := newRenewalFixture(t)
			f.waits("owner", "bss_a", 1, 12*day, 12*day)
			piece, err := f.s.WaitingAudio(t.Context(), f.now, sessionstore.WaitingPiece{}, 10)
			if err != nil || len(piece) != 1 {
				t.Fatalf("due: %v %v", piece, err)
			}
			if err := remove(t.Context(), f); err != nil {
				t.Fatal(err)
			}
			// The pass had listed the piece already.
			if said, err := f.renewal.renew(t.Context(), piece[0]); err != nil || said != "refused" || f.bucket.rewrites != 0 {
				t.Fatalf("renewal said %q %v after %d copies", said, err, f.bucket.rewrites)
			}
			f.purge()
			if n := f.bucket.left(); n != 0 {
				t.Fatalf("%d versions left", n)
			}
		})
		t.Run(name+" during", func(t *testing.T) {
			f := newRenewalFixture(t)
			f.waits("owner", "bss_a", 1, 12*day, 12*day)
			done := make(chan error, 1)
			f.bucket.during = func() {
				go func() {
					err := remove(t.Context(), f)
					f.purge()
					done <- err
				}()
				f.untilBlocked()
			}
			if got := f.run(); got != "renewed 1, ok" {
				t.Fatalf("pass said %q", got)
			}
			if err := <-done; err != nil {
				t.Fatal(err)
			}
			if n := f.bucket.left(); n != 0 {
				t.Fatalf("%d versions left", n)
			}
			f.at(f.now.Add(12 * day))
			f.bucket.during = nil
			if got := f.run(); got != "ok" || f.bucket.left() != 0 {
				t.Fatalf("a later pass said %q and left %d versions", got, f.bucket.left())
			}
		})
	}
}

// A pass can take minutes, so a piece is looked at again right before its copy.
func TestAudioRenewalLooksAgainBeforeTheCopy(t *testing.T) {
	for name, meanwhile := range map[string]string{
		"a save has started":    "UPDATE sessions SET audio_wait=NULL",
		"its audio was saved":   "UPDATE session_chunks SET audio_state='saved'",
		"nothing is owed now":   "UPDATE sessions SET audio_retry_at=NULL",
		"it was renewed before": "UPDATE session_chunks SET object_generation=object_generation+1000000::bigint*86400*5",
	} {
		t.Run(name, func(t *testing.T) {
			f := newRenewalFixture(t)
			f.waits("owner", "bss_a", 1, 12*day, 12*day)
			listed, err := f.s.WaitingAudio(t.Context(), f.now, sessionstore.WaitingPiece{}, 10)
			if err != nil || len(listed) != 1 {
				t.Fatalf("due: %v %v", listed, err)
			}
			f.exec(meanwhile)
			if said, err := f.renewal.renew(t.Context(), listed[0]); err != nil || said != "settled" || f.bucket.rewrites != 0 {
				t.Fatalf("renewal said %q %v after %d copies", said, err, f.bucket.rewrites)
			}
		})
	}
}

// untilBlocked returns once the deletion waits for the owner's lock.
func (f *renewalFixture) untilBlocked() {
	for range 500 {
		var blocked bool
		err := f.pool.QueryRow(f.t.Context(), "SELECT EXISTS (SELECT FROM pg_locks WHERE locktype='advisory' AND NOT granted)").Scan(&blocked)
		if err != nil || blocked {
			return
		}
		time.Sleep(10 * time.Millisecond)
	}
	f.t.Error("the deletion did not wait for the copy that was being written")
}

// The worker ends after the copy and before its record.
func TestUnrecordedAudioRenewal(t *testing.T) {
	unrecorded := func(t *testing.T) *renewalFixture {
		t.Helper()
		f := newRenewalFixture(t)
		f.waits("owner", "bss_a", 1, 12*day, 12*day)
		old := f.recorded()
		if err := f.q.Tenant(t.Context(), "owner", func(scope *queue.Scope) error {
			var key session.IdempotencyKey
			if err := f.pool.QueryRow(t.Context(), "SELECT chunk_key FROM session_chunks").Scan(&key); err != nil {
				return err
			}
			_, copied, err := f.objects.Renew(t.Context(), scope.Admitting(), key, session.ObjectRef{URI: "gs://bucket/" + f.names("bss_a")[0], Generation: old})
			if err == nil && !copied {
				err = errors.New("nothing copied")
			}
			return err
		}); err != nil {
			t.Fatal(err)
		}
		if f.recorded() != old || f.bucket.left() != 2 {
			t.Fatal("the copy was recorded")
		}
		return f
	}
	t.Run("the next pass records it", func(t *testing.T) {
		f := unrecorded(t)
		if got := f.run(); got != "adopted 1, ok" || f.bucket.rewrites != 1 || f.recorded() != f.bucket.current(f.names("bss_a")[0]).Generation {
			t.Fatalf("pass said %q after %d copies", got, f.bucket.rewrites)
		}
	})
	t.Run("a deletion removes it", func(t *testing.T) {
		f := unrecorded(t)
		if err := f.privacy.EnqueueConversation(t.Context(), "owner", "conv-bss_a"); err != nil {
			t.Fatal(err)
		}
		f.purge()
		if got := f.run(); got != "ok" || f.bucket.left() != 0 {
			t.Fatalf("pass said %q and %d versions are left", got, f.bucket.left())
		}
	})
}

func TestAudioRenewalKeepsToItsDailyLimit(t *testing.T) {
	f := newRenewalFixture(t)
	late := f.now.UTC().Truncate(day).Add(23 * time.Hour)
	f.waits("owner", "bss_a", 2, 12*day, 12*day)
	f.waits("other", "bss_b", 3, 12*day, 11*day+time.Hour)
	f.waits("listed", "bss_c", 1, 12*day, 13*day)
	for _, step := range []struct {
		after time.Duration
		limit int
		want  string
	}{
		{0, 3, "renewed 3, excluded 1, limit"},
		{10 * time.Minute, 3, "excluded 1, limit"}, // A restart does not start the day anew.
		{20 * time.Minute, 4, "renewed 1, excluded 1, limit"},
		{2 * time.Hour, 3, "renewed 1, excluded 1, ok"},
	} {
		f.at(late.Add(step.after))
		f.secrets["list"] = renewalList(f.now, "listed")
		f.renewal.cfg.DailyFiles = step.limit
		if got := f.run(); got != step.want {
			t.Fatalf("after %v the pass said %q, want %q", step.after, got, step.want)
		}
	}
}

// Every doubt about the list ends in no renewal at all, also when the last list was good.
func TestAudioRenewalNeedsAWholeList(t *testing.T) {
	for name, spoil := range map[string]func(*renewalFixture){
		"unreadable":     func(f *renewalFixture) { f.failing = errors.New("unavailable") },
		"missing":        func(f *renewalFixture) { delete(f.secrets, "list") },
		"without a key":  func(f *renewalFixture) { delete(f.secrets, "key") },
		"without anyone": func(f *renewalFixture) { f.secrets["list"] = renewalList(f.now) },
		"too short":      func(f *renewalFixture) { f.renewal.cfg.LeastEntries = 2 },
		"cut off":        func(f *renewalFixture) { f.secrets["list"] = f.secrets["list"][:90] },
		"changed":        func(f *renewalFixture) { f.secrets["list"][20]++ },
		"too old":        func(f *renewalFixture) { f.secrets["list"] = renewalList(f.now.Add(-73*time.Hour), "somebody-else") },
	} {
		t.Run(name, func(t *testing.T) {
			f := newRenewalFixture(t)
			f.waits("owner", "bss_a", 1, 12*day, 12*day)
			if err := f.renewal.readList(t.Context()); err != nil {
				t.Fatal(err)
			}
			f.renewal.readAt = f.now.Add(-2 * time.Hour) // The good list is due to be read again.
			spoil(f)
			if got := f.run(); got != "list, failed" || f.bucket.rewrites != 0 {
				t.Fatalf("pass said %q after %d copies", got, f.bucket.rewrites)
			}
			if metricValue(t, f.renewal.listEntries) != 0 {
				t.Fatal("the spoiled list still shows as in use")
			}
		})
	}
}

func TestAudioRenewalFollowsTheLeader(t *testing.T) {
	f := newRenewalFixture(t)
	f.waits("owner", "bss_a", 1, 12*day, 12*day)
	f.renewal.leads = func(context.Context) bool { return false }
	if got := f.run(); got != "" || f.bucket.rewrites != 0 {
		t.Fatalf("a follower said %q", got)
	}
}

func TestSaveSaysWhyItWaits(t *testing.T) {
	f := newRenewalFixture(t)
	f.waits("owner", "bss_a", 1, 12*day, 12*day)
	for body, want := range map[string]int{
		`{"session":"bss_a","pieces":{},"finished":true,"waiting":"unplaced"}`:    http.StatusUnprocessableEntity,
		`{"session":"bss_a","pieces":{},"finished":false,"waiting":"saving_off"}`: http.StatusUnprocessableEntity,
		`{"session":"bss_a","pieces":{},"finished":false}`:                        http.StatusOK,
	} {
		if code, _ := f.call("owner", sessionAudioSavedPath, body); code != want {
			t.Errorf("%s = %d, want %d", body, code, want)
		}
	}
	reason := func() string {
		var wait string
		if err := f.pool.QueryRow(t.Context(), "SELECT COALESCE(audio_wait,'none') FROM sessions").Scan(&wait); err != nil {
			t.Fatal(err)
		}
		return wait
	}
	if got := reason(); got != "unplaced" {
		t.Fatalf("a refused call changed the reason to %q", got)
	}
	// The next save starts without a reason, so it is not renewed while it runs.
	f.exec("UPDATE sessions SET audio_retry_at=$1", f.now.Add(-time.Minute))
	if _, err := f.s.OverdueAudio(t.Context(), f.now); err != nil {
		t.Fatal(err)
	}
	if got := reason(); got != "none" {
		t.Fatalf("a claimed save still waits: %q", got)
	}
	if got := f.run(); got != "ok" {
		t.Fatalf("pass said %q during a save", got)
	}
	// Nor does a finished one leave a reason behind for the pieces that come later.
	f.exec("UPDATE sessions SET audio_wait='unplaced'")
	if code, _ := f.call("owner", sessionAudioSavedPath, `{"session":"bss_a","pieces":{},"finished":true}`); code != http.StatusOK || reason() != "none" {
		t.Fatalf("a finished save = %d and left %q", code, reason())
	}
}

func TestReadAudioRenewal(t *testing.T) {
	const names = `"list":"projects/p/secrets/l","key":"projects/p/secrets/k"`
	for raw, want := range map[string]audioRenewalConfig{
		"":    {},
		"off": {},
		`{` + names + `,"least_entries":7,"daily_files":10000}`: {List: "projects/p/secrets/l", Key: "projects/p/secrets/k", LeastEntries: 7, DailyFiles: 10_000},
	} {
		if got, err := readAudioRenewal(func(string) (string, bool) { return raw, raw != "" }); err != nil || got != want || got.on() != (want.DailyFiles > 0) {
			t.Errorf("%q = %+v %v", raw, got, err)
		}
	}
	for _, raw := range []string{
		"on", "{}", "[]",
		`{` + names + `,"least_entries":7,"daily_files":10001}`,
		`{` + names + `,"least_entries":7,"daily_files":0}`,
		`{` + names + `,"daily_files":5}`,
		`{` + names + `,"least_entries":7}`,
		`{` + names + `,"least_entries":7,"daily_files":5,"reasons":["saving_off"]}`,
		`{` + names + `,"least_entries":7,"daily_files":5} {}`,
		`{"list":"projects/p/secrets/l","key":"projects/p/secrets/l","least_entries":7,"daily_files":5}`,
		`{"list":"l","key":"projects/p/secrets/k","least_entries":7,"daily_files":5}`,
		`{"list":"projects/p/secrets/l/versions/3","key":"projects/p/secrets/k","least_entries":7,"daily_files":5}`,
	} {
		if got, err := readAudioRenewal(func(string) (string, bool) { return raw, true }); err == nil {
			t.Errorf("%s was accepted: %+v", raw, got)
		}
	}
}
