package main

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"google.golang.org/api/idtoken"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// published publishes the owner's sound as the worker does, and returns the words of its conversations.
func (f *handoverFixture) published() string {
	f.t.Helper()
	f.publish()
	return strings.Join(f.texts(), " ")
}

func (f *handoverFixture) hear() {
	f.t.Helper()
	f.tenant(func(a queue.Admitting) error {
		leases, err := f.gpu.store.ClaimGPU(f.t.Context(), 1, 1, 7200, time.Minute, 3)
		if err != nil || len(leases) != 1 {
			f.t.Fatalf("GPU claim: %v %v", leases, err)
		}
		granted, err := f.gpu.store.Authorize(f.t.Context(), a, handoverKey(), leases[0].Reservation())
		if err != nil || !granted {
			f.t.Fatalf("grant: %t %v", granted, err)
		}
		_, err = f.gpu.store.Settle(f.t.Context(), a, handoverKey(), leases[0].Reservation(), session.Result{SpeechSeconds: 1, Paid: true,
			Payload: json.RawMessage(`{"audio_seconds":10,"speech_seconds":1,"language":"en","words":[{"word":"Hello.","speaker":"SPEAKER_00","timestamp":[1,2]}],
				"diarization":{"turns":[{"start":1,"end":2,"speaker":"SPEAKER_00"}]},"speech_spans":[{"start":1,"end":2}]}`)})
		return err
	})
}

func (f *handoverFixture) show(first, last float64) int {
	f.t.Helper()
	sessions, err := f.gpu.store.ShowHidden(f.t.Context(), "owner", first, last, f.writer())
	if err != nil {
		f.t.Fatal(err)
	}
	return sessions
}

// allow is what backend/utils/support/late_sound.py writes on the mark first.
func (f *handoverFixture) allow() {
	f.t.Helper()
	ref := f.db.Raw.Doc("users/owner/deleted_conversations/gone")
	doc, err := ref.Get(f.t.Context())
	if err != nil {
		f.t.Fatal(err)
	}
	fields := doc.Data()
	fields["late_sound_shown_at"] = time.Now()
	if _, err := ref.Set(f.t.Context(), fields); err != nil {
		f.t.Fatal(err)
	}
}

// Until their term is over the words come back however long ago they were hidden, also without their sound.
func TestHiddenSoundOfADeletionIsShownAgain(t *testing.T) {
	f := deletedBefore(t, nil)
	if _, err := f.db.Raw.Doc("users/owner").Set(t.Context(), map[string]any{"data_protection_level": "standard"}); err != nil {
		t.Fatal(err)
	}
	f.hear()
	if text := f.published(); text != "" {
		t.Fatalf("deleted words shown: %q", text)
	}
	// It ends as an upload without words does: no conversation, and nothing left to publish.
	if rows, err := f.db.Raw.Collection("users/owner/conversations").Documents(t.Context()).GetAll(); err != nil || len(rows) != 0 {
		t.Fatalf("%d conversations: %v", len(rows), err)
	}
	if open := f.one("SELECT count(*) FROM sessions WHERE empty_at IS NULL OR dirty_since IS NOT NULL"); open != 0 {
		t.Fatal("the session is still open")
	}
	// While the mark still hides it, asking changes nothing that a person sees.
	if got := f.show(90, 130); got != 1 || f.published() != "" {
		t.Fatalf("shown against the mark: %v", got)
	}
	f.allow()
	if got := f.show(200, 300); got != 0 {
		t.Fatalf("another time: %v", got)
	}
	f.exec("UPDATE hidden_speech SET received_at=now()-interval '400 days',hidden_at=now()-interval '400 days'")
	if got := f.show(90, 130); got != 1 {
		t.Fatalf("shown %v", got)
	}
	if text := f.published(); text != "Hello." {
		t.Fatalf("text %q", text)
	}
	if got := f.show(90, 130); got != 0 || f.published() != "Hello." {
		t.Fatalf("a repeat changed something: %v", got)
	}
}

// Words whose term is over are not brought back, whether or not something has erased them yet.
func TestWordsWhoseTermIsOverAreNotShown(t *testing.T) {
	f := openPhoneFixture(t)
	f.erase(90, 140)
	f.send("", 100)
	f.publish()
	f.allow()
	f.exec("UPDATE hidden_speech SET hidden_until=statement_timestamp()-interval '1 second'")
	if got := f.show(80, 150); got != 0 || f.hidden() != 1 || len(f.bucket().renewed) != 0 {
		t.Fatalf("%d shown, %v hidden, %d copies renewed", got, f.hidden(), len(f.bucket().renewed))
	}
	f.exec("UPDATE hidden_speech SET hidden_until=statement_timestamp()+interval '1 minute'")
	if got := f.show(80, 150); got != 1 || f.hidden() != 0 {
		t.Fatalf("%d shown before the end, %v hidden", got, f.hidden())
	}
}

// A row says whether all of its words lie in time that was surely deleted. The clock margin is not.
func TestHiddenWordsSayWhetherTheyWereSurelyDeleted(t *testing.T) {
	for until, sure := range map[int64]float64{140: 1, 100: 0} {
		f := openPhoneFixture(t)
		f.erase(90, until)
		f.send("", 100)
		f.publish()
		if got := f.one("SELECT sum(sure::int) FROM hidden_speech"); f.hidden() != 1 || got != sure {
			t.Fatalf("deleted until %d: %v hidden, sure %v", until, f.hidden(), got)
		}
	}
}

// The saver must know which sound belongs to words that a deletion left out.
func TestSessionAudioNamesTheTimeADeletionLeftOut(t *testing.T) {
	f := newSessionAudioFixture(t)
	f.seed("owner", "bss_a", "conv-a", 2)
	f.exec(`UPDATE session_chunks SET metadata=metadata||'{"deleted_time":[[0,1.5]]}'::jsonb WHERE capture_start_s=102`)
	code, raw := f.raw("owner", sessionAudioPath, `{"session":"bss_a","after":""}`)
	if code != http.StatusOK || strings.Count(string(raw), `"deleted"`) != 1 || !strings.Contains(string(raw), `"deleted":[[0,1.5]]`) {
		t.Fatalf("%d %s", code, raw)
	}
}

func TestOnlyThePrivacyWriterShowsHiddenSound(t *testing.T) {
	f := deletedBefore(t, nil)
	f.hear()
	f.published()
	mux := http.NewServeMux()
	registerLateSound(mux, batchComputeEndpoint{caller: authorizeBatchCompute(func(_ context.Context, token, _ string) (*idtoken.Payload, error) {
		return &idtoken.Payload{Issuer: "accounts.google.com", Subject: token}, nil
	}, "worker-audience", "privacy")}, f.gpu.store, f.writer())
	for _, tc := range []struct {
		token, times string
		want         int
	}{{"", `"first":90,"last":130`, 401}, {"compute", `"first":90,"last":130`, 403}, {"privacy", `"first":130,"last":90`, 400}, {"privacy", `"last":130`, 400},
		{"privacy", `"first":90,"last":86491`, 400}, {"privacy", `"first":90,"last":86490`, 200}} {
		r := httptest.NewRequestWithContext(t.Context(), http.MethodPost, sessionPrivacyPath+"/show-late-sound", strings.NewReader(`{"version":1,"uid":"owner",`+tc.times+`}`))
		if tc.token != "" {
			r.Header.Set("Authorization", "Bearer "+tc.token)
		}
		w := httptest.NewRecorder()
		mux.ServeHTTP(w, r)
		if w.Code != tc.want || (w.Code == 200 && !strings.Contains(w.Body.String(), `"sessions":1`)) {
			t.Fatalf("%q %s: %d %s", tc.token, tc.times, w.Code, w.Body)
		}
	}
}
