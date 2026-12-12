package pushdfcm

import (
	"maps"
	"net/http"
	"slices"
	"sync"
	"testing"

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
