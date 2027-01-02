package pushdfcm

import (
	"errors"
	"slices"
	"strconv"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestTokensReadsLikeGetAllTokens(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	ctx := t.Context()
	set := func(path string, fields map[string]any) {
		t.Helper()
		if _, err := b.Raw.Doc(path).Set(ctx, fields); err != nil {
			t.Fatal(err)
		}
	}
	set("users/u1", map[string]any{"fcm_token": "legacy"})
	set("users/u1/fcm_tokens/b", map[string]any{"token": "tb"})
	set("users/u1/fcm_tokens/a", map[string]any{"token": "ta"})
	set("users/u1/fcm_tokens/c", map[string]any{"token": ""})
	set("users/u1/fcm_tokens/d", map[string]any{"device": "no token"})
	set("users/u2", map[string]any{"fcm_token": "same"})
	set("users/u2/fcm_tokens/x", map[string]any{"token": "same"})
	store := FirestoreTokens{Docs: b.Store}
	for uid, want := range map[string][]string{"u1": {"ta", "tb", "legacy"}, "u2": {"same"}, "nobody": nil} {
		got, err := store.Tokens(ctx, uid)
		if err != nil || !slices.Equal(got, want) {
			t.Errorf("Tokens(%s) = %v, %v; want %v", uid, got, err, want)
		}
	}
	b.Mark(t, "u1", map[string]any{"wipe_status": "pending"})
	if _, err := store.Tokens(ctx, "u1"); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("deleting owner: %v", err)
	}
}

func TestTokensStopsPastTheSendEachLimit(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	ctx := t.Context()
	batch := b.Raw.BulkWriter(ctx)
	for i := range maxTokens + 20 {
		if _, err := batch.Set(b.Raw.Doc("users/u/fcm_tokens/"+strconv.Itoa(1000+i)), map[string]any{"token": strconv.Itoa(i)}); err != nil {
			t.Fatal(err)
		}
	}
	batch.End()
	got, err := FirestoreTokens{Docs: b.Store}.Tokens(ctx, "u")
	if err != nil || len(got) <= maxTokens || len(got) > maxTokens+tokensPage {
		t.Fatalf("%d tokens, %v", len(got), err)
	}
}

func TestRemoveDeletesOnlyTheOwnersListedTokens(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	ctx := t.Context()
	for path, token := range map[string]string{
		"users/u1/fcm_tokens/a": "gone", "users/u1/fcm_tokens/b": "keep", "users/u1/fcm_tokens/c": "gone",
		"users/u2/fcm_tokens/a": "gone",
	} {
		if _, err := b.Raw.Doc(path).Set(ctx, map[string]any{"token": token}); err != nil {
			t.Fatal(err)
		}
	}
	parent := b.Raw.Doc("users/u1")
	if _, err := parent.Set(ctx, map[string]any{"fcm_token": "gone", "name": "kept"}); err != nil {
		t.Fatal(err)
	}
	store := FirestoreTokens{Docs: b.Store}
	if err := store.Remove(ctx, "u1", map[string]string{"gone": "NOT_FOUND", "unknown": "NOT_FOUND"}, time.Now()); err != nil {
		t.Fatal(err)
	}
	profile, err := parent.Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if _, exists := profile.Data()["fcm_token"]; exists || profile.Data()["name"] != "kept" {
		t.Fatal("legacy cleanup did not preserve the rest of the profile")
	}
	if got, err := store.Tokens(ctx, "u1"); err != nil || !slices.Equal(got, []string{"keep"}) {
		t.Fatalf("tokens left = %v, %v", got, err)
	}
	for path, want := range map[string]bool{
		"users/u1/fcm_tokens/a": false, "users/u1/fcm_tokens/b": true, "users/u1/fcm_tokens/c": false,
		"users/u2/fcm_tokens/a": true,
	} {
		snap, err := b.Raw.Doc(path).Get(ctx)
		if exists := err == nil && snap.Exists(); exists != want {
			t.Errorf("%s exists = %v, want %v", path, exists, want)
		}
	}
	b.Mark(t, "u2", map[string]any{"wipe_status": "pending"})
	if err := store.Remove(ctx, "u2", map[string]string{"gone": "NOT_FOUND"}, time.Now()); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("deleting owner: %v", err)
	}
}

func TestRemoveKeepsAFreshTokenOnlyWhenNotRegistered(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	ctx := t.Context()
	since := time.Now().Add(-freshTokenGrace)
	for id, created := range map[string]time.Time{
		"fresh": since.Add(time.Second), "old": since.Add(-time.Second), "malformed": since.Add(time.Second),
	} {
		if _, err := b.Raw.Doc("users/u/fcm_tokens/"+id).Set(ctx, map[string]any{"token": id, "created_at": created}); err != nil {
			t.Fatal(err)
		}
	}
	store := FirestoreTokens{Docs: b.Store}
	refused := map[string]string{"fresh": "NOT_FOUND", "old": "NOT_FOUND", "malformed": "INVALID_REGISTRATION_TOKEN"}
	if err := store.Remove(ctx, "u", refused, since); err != nil {
		t.Fatal(err)
	}
	if got, err := store.Tokens(ctx, "u"); err != nil || !slices.Equal(got, []string{"fresh"}) {
		t.Fatalf("tokens left = %v, %v; want the fresh one", got, err)
	}
}
