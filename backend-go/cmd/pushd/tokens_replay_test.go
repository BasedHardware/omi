package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdfcm"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestPythonTokenCleanup(t *testing.T) {
	t.Parallel()
	data, err := os.ReadFile("testdata/tokens.json")
	if err != nil {
		t.Fatal(err)
	}
	var want []string
	if err = json.Unmarshal(data, &want); err != nil {
		t.Fatal(err)
	}
	b := docstoretest.Open(t)
	store := pushdfcm.FirestoreTokens{Docs: b.Store}
	now := time.Date(2024, 1, 1, 0, 0, 0, 0, time.UTC)
	const uid = "uid-test-pushd"
	refused := map[string]string{}
	for _, code := range []string{"NOT_FOUND", "UNREGISTERED", "INVALID_REGISTRATION_TOKEN"} {
		for _, age := range []int{0, 599, 600, 601, -1} {
			token := fmt.Sprintf("%s-%d", code, age)
			fields := map[string]any{}
			if age < 0 {
				token = code + "-None"
			} else {
				fields["created_at"] = now.Add(-time.Duration(age) * time.Second)
			}
			refused[token] = code
			fields["token"] = token
			if _, setErr := b.Raw.Doc("users/"+uid+"/fcm_tokens/"+token).Set(t.Context(), fields); setErr != nil {
				t.Fatal(setErr)
			}
		}
	}
	if err = store.Remove(t.Context(), uid, refused, now.Add(-10*time.Minute)); err != nil {
		t.Fatal(err)
	}
	got, err := store.Tokens(t.Context(), uid)
	if err != nil || !slices.Equal(got, want) {
		t.Fatalf("remaining %v, err %v, Python %v", got, err, want)
	}
	b.Mark(t, uid, map[string]any{"state": "deleting"})
	if err = store.Remove(t.Context(), uid, refused, now); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("cleanup while deleting: %v", err)
	}
	for _, token := range want {
		if !b.Exists(t, "users/"+uid+"/fcm_tokens/"+token) {
			t.Fatal("changed while deleting")
		}
	}
}
