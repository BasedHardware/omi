package main

import (
	"context"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"google.golang.org/api/idtoken"
)

// Before the builder ends its part of the wait it asks until when Go keeps words of a recording and of that time, and
// whether sound of the recording is still to be shown.
func TestHiddenUntilSaysWhatOfARecordingWaits(t *testing.T) {
	f := openPhoneFixture(t)
	f.hide()
	f.after(10 * oneDay)
	f.send("", 115)
	f.publish()
	latest := int64(f.one("SELECT ceil(extract(epoch FROM max(hidden_until))) FROM hidden_speech"))
	session := f.text("SELECT session_id FROM hidden_speech ORDER BY hidden_until DESC LIMIT 1")
	f.exec("UPDATE hidden_speech SET conversations='{its conversation}' WHERE session_id='" + session + "'")
	ask := func(uid string, first, last float64, recordings ...string) (int64, bool) {
		t.Helper()
		until, sound, err := f.gpu.store.HiddenUntil(t.Context(), uid, recordings, first, last)
		if err != nil {
			t.Fatal(err)
		}
		return until, sound
	}
	for _, tc := range []struct {
		name, uid   string
		recordings  []string
		first, last float64
		want        int64
	}{
		{"its time", "owner", []string{"other"}, 90, 140, latest},
		{"its session", "owner", []string{session}, 1000, 1001, latest},
		{"its conversation", "owner", []string{"its conversation"}, 1000, 1001, latest},
		{"one of several", "owner", []string{"other", session, "another"}, 1000, 1001, latest},
		{"another time and session", "owner", []string{"other", "another"}, 1000, 1001, 0},
		{"another owner", "stranger", []string{session}, 90, 140, 0},
	} {
		if got, sound := ask(tc.uid, tc.first, tc.last, tc.recordings...); got != tc.want || sound {
			t.Fatalf("%s: %d and sound %t, want %d", tc.name, got, sound, tc.want)
		}
	}
	for name, tc := range map[string]struct {
		change string
		want   bool
	}{
		"accepted":              {"UPDATE session_chunks SET state='pending'", true},
		"unpublished":           {"UPDATE sessions SET dirty_since=now(),revision=flushed+1", true},
		"failed":                {"UPDATE session_chunks SET state='failed',settled_at=now()", true},
		"failed long ago":       {"UPDATE session_chunks SET state='failed',settled_at=now()-interval '15 days'", false},
		"unpublished for weeks": {"UPDATE sessions SET dirty_since=now()-interval '8 days',revision=flushed+1", false},
		"deleted":               {"UPDATE sessions SET deleted_at=now()", false},
	} {
		f.exec("UPDATE sessions SET dirty_since=NULL,revision=flushed,deleted_at=NULL,target_conversation_id='its target'")
		f.exec("UPDATE session_chunks SET state='complete'")
		f.exec(tc.change)
		if name == "deleted" {
			f.exec("UPDATE session_chunks SET state='pending'")
		}
		for _, recording := range []string{session, "its target"} {
			if _, sound := ask("owner", 1000, 1001, recording); sound != tc.want {
				t.Fatalf("%s: sound waits: %t", name, sound)
			}
		}
		if _, sound := ask("owner", 90, 140, "other"); sound {
			t.Fatalf("%s: sound of another recording waits", name)
		}
	}
	f.exec("UPDATE hidden_speech SET erase_asked_at=now()")
	if got, _ := ask("owner", 90, 140, session); got != 0 {
		t.Fatal("deleted words are waited for")
	}
}

// The builder can only ask, and only for recordings.
func TestOnlyThePrivacyWriterAsksHowLongWordsWait(t *testing.T) {
	f := openPhoneFixture(t)
	f.hide()
	mux := http.NewServeMux()
	registerLateSound(mux, batchComputeEndpoint{caller: authorizeBatchCompute(func(_ context.Context, token, _ string) (*idtoken.Payload, error) {
		return &idtoken.Payload{Issuer: "accounts.google.com", Subject: token}, nil
	}, "worker-audience", "privacy")}, f.gpu.store, f.writer())
	for _, tc := range []struct {
		token, asked string
		want         int
		answer       string
	}{
		{"", `"first":90,"last":130,"recordings":["rec"]`, 401, ""},
		{"compute", `"first":90,"last":130,"recordings":["rec"]`, 403, ""},
		{"privacy", `"first":130,"last":90,"recordings":["rec"]`, 400, ""},
		{"privacy", `"first":90,"last":130,"recordings":[]`, 400, ""},
		{"privacy", `"first":90,"last":130,"recordings":["a/b"]`, 400, ""},
		{"privacy", `"first":90,"last":130,"recordings":["rec"]`, 200, `"sound_waits":false,"until":1`},
		{"privacy", `"first":300,"last":700000,"recordings":["rec"]`, 200, `"sound_waits":false,"until":0`},
	} {
		r := httptest.NewRequestWithContext(t.Context(), http.MethodPost, sessionPrivacyPath+"/hidden-until", strings.NewReader(`{"version":1,"uid":"owner",`+tc.asked+`}`))
		if tc.token != "" {
			r.Header.Set("Authorization", "Bearer "+tc.token)
		}
		w := httptest.NewRecorder()
		mux.ServeHTTP(w, r)
		if w.Code != tc.want || !strings.Contains(w.Body.String(), tc.answer) {
			t.Fatalf("%q %s: %d %s", tc.token, tc.asked, w.Code, w.Body)
		}
	}
	if f.hidden() != 1 {
		t.Fatal("asking changed something")
	}
}
