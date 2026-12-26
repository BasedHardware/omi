package pushdfcm

import (
	"maps"
	"net/http"
	"slices"
	"sync"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestNotifyRotatedTokenSurvivesPartialFailure(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	store := FirestoreTokens{Docs: b.Store}
	devices := b.Raw.Collection("users/owner/fcm_tokens")
	for id, token := range map[string]string{"a": "unregistered", "b": "bare404", "c": "flaky500", "d": "always503"} {
		if _, err := devices.Doc(id).Set(t.Context(), map[string]any{"token": token}); err != nil {
			t.Fatal(err)
		}
	}

	// Rotate a device after the token snapshot but before any FCM response.
	server := &fcm{scripts: loadGolden(t).Scripts, attempts: map[string]int{}}
	var rotate sync.Once
	handler := http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
		rotate.Do(func() {
			if _, err := devices.Doc("a").Set(req.Context(), map[string]any{"token": "ok"}); err != nil {
				t.Error(err)
			}
		})
		server.ServeHTTP(w, req)
	})
	r := newRecord()
	if err := newSender(t, handler, store, r).Notify(t.Context(), "owner", "title", "body"); err != nil {
		t.Fatal(err)
	}
	if !maps.Equal(server.attempts, map[string]int{"unregistered": 1, "bare404": 1, "flaky500": 2, "always503": 5}) {
		t.Errorf("attempts = %v", server.attempts)
	}
	if !slices.Equal(r.outcomes, []Outcome{Sent}) || !maps.Equal(r.codes, map[string]int{"NOT_FOUND": 2, "OK": 1, "UNAVAILABLE": 1}) {
		t.Errorf("outcomes = %v, codes = %v", r.outcomes, r.codes)
	}
	got, err := store.Tokens(t.Context(), "owner")
	if err != nil || !slices.Equal(got, []string{"ok", "flaky500", "always503"}) {
		t.Fatalf("tokens after cleanup = %v, err = %v", got, err)
	}
}

func TestNotifyKeepsUnknownTokenUntilTenMinutes(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	store := FirestoreTokens{Docs: b.Store}
	r := newRecord()
	token := "unregistered#new"
	if _, err := b.Raw.Doc("users/owner/fcm_tokens/new").Set(t.Context(), map[string]any{"token": token, "created_at": r.now}); err != nil {
		t.Fatal(err)
	}
	server := &fcm{scripts: loadGolden(t).Scripts, attempts: map[string]int{}}
	sender := newSender(t, server, store, r)
	r.now = r.now.Add(599 * time.Second)
	for _, want := range [][]string{{token}, {}} {
		if err := sender.Notify(t.Context(), "owner", "title", "body"); err != nil {
			t.Fatal(err)
		}
		got, err := store.Tokens(t.Context(), "owner")
		if err != nil || !slices.Equal(got, want) {
			t.Fatalf("tokens=%v error=%v want=%v", got, err, want)
		}
		r.now = r.now.Add(time.Second)
	}
	if server.attempts[token] != 2 {
		t.Fatalf("attempts=%v", server.attempts)
	}
}
