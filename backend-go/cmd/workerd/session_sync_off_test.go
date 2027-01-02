package main

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"google.golang.org/api/idtoken"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// setting writes the owner's profile and delivers the notice that Python sends after that commit. The switch is
// later than every upload of the test.
func (f *recordFixture) setting(profile map[string]any, second, state string) int {
	f.t.Helper()
	profile["data_protection_level"] = "standard"
	if _, err := f.db.Raw.Collection("users").Doc(f.uid).Set(f.t.Context(), profile); err != nil {
		f.t.Fatal(err)
	}
	mux := http.NewServeMux()
	registerSessionPrivacy(mux, batchComputeEndpoint{caller: authorizeBatchCompute(
		func(context.Context, string, string) (*idtoken.Payload, error) {
			return &idtoken.Payload{Issuer: "accounts.google.com", Subject: "trusted"}, nil
		}, "worker-audience", "trusted")}, f.privacy)
	r := httptest.NewRequestWithContext(f.t.Context(), http.MethodPost, sessionPrivacyPath, strings.NewReader(
		`{"version":1,"uid":"`+f.uid+`","revision":"2099-12-25T00:00:0`+second+`Z","generation":1,`+state+`}`))
	r.Header.Set("Authorization", "Bearer fixture")
	w := httptest.NewRecorder()
	mux.ServeHTTP(w, r)
	return w.Code
}

func (f *recordFixture) cloudSync(on bool, second string) {
	f.t.Helper()
	state := `"state":"allowed","deleting":false,"purge_staging":true`
	if on {
		state = `"state":"allowed","deleting":false`
	}
	if code := f.setting(map[string]any{"private_cloud_sync_enabled": on}, second, state); code != http.StatusNoContent {
		f.t.Fatalf("notice = %d", code)
	}
}

func (f *recordFixture) audioLeft() int {
	return f.count("SELECT count(*) FROM session_chunks WHERE object_uri IS NOT NULL")
}

// Whenever the switch comes, the recording the server already accepted gets its text and keeps its audio.
func TestCloudSyncOffPublishesAcceptedRecordingAndKeepsItsAudio(t *testing.T) {
	t.Parallel()
	for name, run := range map[string]func(*recordFixture){
		"waiting": func(f *recordFixture) {
			f.cloudSync(false, "1")
			f.settle()
		},
		"during transcription": func(f *recordFixture) {
			ctx := f.t.Context()
			leases, err := f.store.Claim(ctx, session.GPU, 4, 400, time.Minute)
			if err != nil || len(leases) != 1 {
				f.t.Fatalf("claim: %v %v", leases, err)
			}
			held := leases[0]
			f.sid = held.Chunk.SessionID
			f.scope(func(a queue.Admitting) error {
				if granted, err := f.store.Authorize(ctx, a, held.Chunk.Key, held.Reservation()); err != nil || !granted {
					f.t.Fatalf("grant: %t %v", granted, err)
				}
				f.cloudSync(false, "1")
				settled, err := f.store.Settle(ctx, a, held.Chunk.Key, held.Reservation(), session.Result{SpeechSeconds: 3.5, Paid: true,
					Payload: []byte(`{"audio_seconds":6,"speech_seconds":3.5,"words":[{"word":"Batch words.","timestamp":[1.25,4.75]}]}`)})
				if err == nil && !settled {
					f.t.Fatal("the switch revoked a running transcription")
				}
				return err
			})
		},
		"transcribed and not published": func(f *recordFixture) {
			f.settle()
			f.cloudSync(false, "1")
		},
		"waiting for minutes": func(f *recordFixture) {
			ctx := f.t.Context()
			if err := f.queue.HoldCondition(ctx, f.uid, queue.Entitlement, 1); err != nil {
				f.t.Fatal(err)
			}
			f.cloudSync(false, "1")
			if leases, err := f.store.Claim(ctx, session.GPU, 4, 400, time.Minute); err != nil || len(leases) != 0 {
				f.t.Fatalf("transcribed without minutes: %v %v", leases, err)
			}
			if err := f.purgePass(); err != nil {
				f.t.Fatal(err)
			}
			if f.audioLeft() != 1 {
				f.t.Fatal("audio that waits for minutes was erased")
			}
			if err := f.queue.Release(ctx, f.uid, queue.Entitlement, 2); err != nil {
				f.t.Fatal(err)
			}
			f.settle()
		},
		"off and on again": func(f *recordFixture) {
			f.cloudSync(false, "1")
			f.cloudSync(true, "2")
			f.settle()
		},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			f, wire := closedUpload(t, false)
			if code := f.post(f.uid, wire); code != http.StatusOK {
				t.Fatalf("admit: %d", code)
			}
			run(f)
			f.publishTwice()
			if words := f.words(f.sid); words != 1 {
				t.Fatalf("published %d chunks", words)
			}
			for range 2 {
				if err := f.purgePass(); err != nil {
					t.Fatal(err)
				}
			}
			if got := f.audioLeft(); got != 1 {
				t.Fatalf("kept the audio of %d transcribed chunks, want 1", got)
			}
			if f.words(f.sid) != 1 || f.count("SELECT count(*) FROM session_chunks WHERE state='complete' AND result IS NOT NULL") != 1 {
				t.Fatal("the cleanup took the text")
			}
		})
	}
}

// Every way of finishing a transcription drops audio that arrived after the switch, and keeps audio from before it.
// A failed one keeps it either way, because it can still become text.
func TestCloudSyncOffErasesOnlyAudioThatArrivedLater(t *testing.T) {
	t.Parallel()
	for name, tc := range map[string]struct {
		finish func(keptAudio, func())
		state  session.State
		route  session.Route
		kept   bool
	}{
		"gpu":       {finish: func(k keptAudio, off func()) { off(); k.completeGPU() }, state: session.Complete, route: session.GPU},
		"no speech": {finish: func(k keptAudio, off func()) { off(); k.failGPU(new(.9)) }, state: session.Complete, route: session.GPU},
		"vendor": {finish: func(k keptAudio, off func()) {
			off()
			k.failGPU(new(6.0))
			k.vendor(session.Modulate, &countingVendor{words: heardWords()})
		}, state: session.Complete, route: session.Modulate},
		"recovered vendor reply": {finish: func(k keptAudio, off func()) { k.replayReceipt(off) }, state: session.Complete, route: session.Modulate},
		"failed": {finish: func(k keptAudio, off func()) {
			off()
			k.gpu.store.SecondTranscriber = false
			k.failGPU(new(6.0))
		}, state: session.Failed, route: session.GPU, kept: true},
	} {
		for when, switched := range map[string]time.Time{"arrived later": time.Unix(1234, 0), "from before": time.Now().Add(time.Hour).Truncate(time.Microsecond)} {
			t.Run(name+" "+when, func(t *testing.T) {
				t.Parallel()
				k := newKeptAudio(t, true)
				tc.finish(k, func() {
					if err := k.privacy.Apply(t.Context(), sessionprivacy.Notice{UID: "owner", Revision: switched, PurgeStaging: true}); err != nil {
						t.Fatal(err)
					}
				})
				k.want(tc.state, tc.route)
				k.purge()
				if kept := k.bucket.names() != ""; kept != (tc.kept || when == "from before") {
					t.Fatalf("audio left: %q", k.bucket.names())
				}
			})
		}
	}
}

func TestCloudSyncOffAdmitsNothingNew(t *testing.T) {
	t.Parallel()
	f, wire := closedUpload(t, false)
	if code := f.post(f.uid, wire); code != http.StatusOK {
		t.Fatalf("admit: %d", code)
	}
	f.cloudSync(false, "1")
	next := wire
	next.Chunks = append([]sessionAudioWire(nil), wire.Chunks...)
	next.Chunks[0].Capture += 600
	if code := f.post(f.uid, next); code != http.StatusGone || f.count("SELECT count(*) FROM session_chunks") != 1 {
		t.Fatalf("upload with cloud sync off = %d", code)
	}
	// The store repeats the fence at commit, for an upload that was staged before the switch.
	f.scope(func(a queue.Admitting) error {
		key := session.IdempotencyKey(strings.Repeat("c", 64))
		_, _, err := f.store.Admit(t.Context(), a, session.Chunk{UID: f.uid, Key: key, CaptureStart: recordCapture + 900,
			CaptureEnd: recordCapture + 901, State: session.Pending, Route: session.GPU, Object: session.ObjectRef{URI: "gs://test/c", Generation: 7}})
		if !errors.Is(err, queue.ErrErased) {
			t.Fatalf("commit with cloud sync off: %v", err)
		}
		return nil
	})
	f.cloudSync(true, "2")
	if code := f.post(f.uid, next); code != http.StatusOK || f.count("SELECT count(*) FROM session_chunks") != 2 {
		t.Fatalf("upload with cloud sync on again = %d", code)
	}
}

// Deleting the account right after the switch stops the work that the switch let run.
func TestAccountDeletionAfterCloudSyncOff(t *testing.T) {
	t.Parallel()
	f, wire := closedUpload(t, false)
	if code := f.post(f.uid, wire); code != http.StatusOK {
		t.Fatalf("admit: %d", code)
	}
	f.cloudSync(false, "1")
	off := func() map[string]any { return map[string]any{"private_cloud_sync_enabled": false} }
	claimed := func() int {
		leases, err := f.store.Claim(t.Context(), session.GPU, 4, 400, time.Minute)
		if err != nil {
			t.Fatal(err)
		}
		return len(leases)
	}
	// While the deletion can be cancelled, nothing runs and nothing is erased.
	if code := f.setting(off(), "2", `"state":"refused","deleting":false`); code != http.StatusNoContent {
		t.Fatalf("grace notice = %d", code)
	}
	if err := f.purgePass(); err != nil {
		t.Fatal(err)
	}
	if claimed() != 0 || f.audioLeft() != 1 {
		t.Fatal("a deletion grace period ran or erased the recording")
	}
	if code := f.setting(off(), "3", `"state":"refused","deleting":true`); code != http.StatusNoContent {
		t.Fatalf("deletion notice = %d", code)
	}
	for range 3 {
		if err := f.purgePass(); err != nil {
			t.Fatal(err)
		}
	}
	if claimed() != 0 || f.count("SELECT count(*) FROM session_chunks") != 0 || f.count("SELECT count(*) FROM sessions") != 0 {
		t.Fatal("the deleted account kept a recording")
	}
}

// Encryption and a running protection change still refuse words of accepted audio.
func TestProtectionStillRefusesAcceptedWords(t *testing.T) {
	t.Parallel()
	for name, profile := range map[string]map[string]any{
		"end-to-end encryption": {"data_protection_level": "e2ee", "private_cloud_sync_enabled": false},
		"protection change":     {"data_protection_level": "standard", "private_cloud_sync_enabled": false, "migration_status": "running"},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			f, wire := closedUpload(t, false)
			if code := f.post(f.uid, wire); code != http.StatusOK {
				t.Fatalf("admit: %d", code)
			}
			f.settle()
			if _, err := f.db.Raw.Collection("users").Doc(f.uid).Set(t.Context(), profile); err != nil {
				t.Fatal(err)
			}
			if err := f.publishExternal(f.runtime.writer); !errors.Is(err, batchconv.ErrPrivacy) || f.db.Exists(t, "users/"+f.uid+"/conversations/"+f.sid) {
				t.Fatalf("published words the owner's protection refuses: %v", err)
			}
		})
	}
}
