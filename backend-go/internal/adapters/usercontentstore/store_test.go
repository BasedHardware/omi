package usercontentstore_test

import (
	"context"
	"errors"
	"maps"
	"os"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/usercontentstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/usercontent"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestFencedWrites(t *testing.T) {
	t.Parallel()
	docs := docstoretest.Open(t)
	ctx := t.Context()
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: "owner"}})
	store := usercontentstore.New(docs.Store, nil, clock.Fixed{T: time.Date(2026, 1, 2, 3, 4, 5, 0, time.UTC)}, nil)
	u := usercontent.Usage{Date: "2026-01-02", Zone: "UTC", Device: "device", Counters: map[string]int64{"listening_seconds": 12}}
	if stepErr := store.Usage(ctx, call, u); stepErr != nil {
		t.Fatal(stepErr)
	}
	u.Counters["listening_seconds"] = 5
	if stepErr := store.Usage(ctx, call, u); stepErr != nil {
		t.Fatal(stepErr)
	}
	snap, err := docs.Raw.Doc("users/owner/desktop_daily_usage/2026-01-02__device").Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if snap.Data()["listening_seconds"] != int64(12) {
		t.Fatal("an older heartbeat lowered the stored counter")
	}
	if _, stepErr := store.PatchProfile(ctx, call, usercontent.Record{"profile_text": "example", "source": "user_edit"}); stepErr != nil {
		t.Fatal(stepErr)
	}
	profile, err := store.PatchProfile(ctx, call, usercontent.Record{"data_sources_used": int64(1)})
	if err != nil || profile["profile_text"] != "example" || profile["source"] != "user_edit" {
		t.Fatalf("partial patch lost existing profile: %v", err)
	}
	store.PersonView = func(row map[string]any, _ string) (map[string]any, error) {
		return map[string]any{"id": row["id"]}, nil
	}
	person, err := store.CreatePerson(ctx, call, "Sample Person")
	if err != nil {
		t.Fatal(err)
	}
	id, ok := person["id"].(string)
	if !ok {
		t.Fatal("created person has no id")
	}
	again, err := store.CreatePerson(ctx, call, "sample person")
	if err != nil || again["id"] != id {
		t.Fatalf("name retry mismatch: %v", err)
	}
	if stepErr := store.RenamePerson(ctx, call, id, "Renamed Person"); stepErr != nil {
		t.Fatal(stepErr)
	}
	generation, err := docs.Raw.Doc("users/owner/people_meta/generation").Get(ctx)
	if err != nil || generation.Data()["generation"] != int64(2) {
		t.Fatalf("people generation mismatch: %v", err)
	}
	docs.Mark(t, "owner", map[string]any{"status": "deleting"})
	if err := store.Usage(ctx, call, u); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("expected deletion fence, got %v", err)
	}
}

func TestSharedProjection(t *testing.T) {
	t.Parallel()
	docs := docstoretest.Open(t)
	cache := redistest.Open(t, os.Getenv)
	ctx := t.Context()
	owner := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: "owner"}})
	public := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthNone}})
	store := usercontentstore.New(docs.Store, cache, clock.Fixed{}, nil)
	id := "share-" + owner.Operation("test")
	if _, err := docs.Raw.Collection("users").Doc("owner").Collection("daily_summaries").Doc(id).Set(ctx, map[string]any{
		"headline": "Straße", "date": "2026-01-02", "locations": []map[string]any{{"address": "private example"}},
		"stats": map[string]any{"watching_by_hour": []map[string]any{{"hour": "2026-01-02T01:00:00Z", "minutes": 1}}, "total_conversations": 2},
	}); err != nil {
		t.Fatal(err)
	}
	rows, err := store.Recaps(ctx, owner, usercontent.Page{Limit: 10, Query: "STRASSE"})
	if err != nil || len(rows) != 1 {
		t.Fatalf("Unicode recap search: got %d rows, %v", len(rows), err)
	}
	if stepErr := store.Visibility(ctx, owner, id, "shared"); stepErr != nil {
		t.Fatal(stepErr)
	}
	row, err := store.Shared(ctx, public, id)
	if err != nil {
		t.Fatal(err)
	}
	stats, ok := row["stats"].(map[string]any)
	if row["locations"] != nil || !ok || stats["watching_by_hour"] != nil {
		t.Fatal("shared response exposed private fields")
	}
	if stepErr := store.Visibility(ctx, owner, id, "private"); stepErr != nil {
		t.Fatal(stepErr)
	}
	if _, stepErr := cache.Do(ctx, "SET", "daily-summary:"+id, "owner"); stepErr != nil {
		t.Fatal(stepErr)
	}
	if _, err := store.Shared(ctx, public, id); !errors.Is(err, usercontent.ErrMissing) {
		t.Fatalf("stale share index returned %v", err)
	}
	if stepErr := store.Visibility(ctx, owner, id, "shared"); stepErr != nil {
		t.Fatal(stepErr)
	}
	docs.Mark(t, "owner", map[string]any{"status": "deleting"})
	if _, err := store.Shared(ctx, public, id); !errors.Is(err, usercontent.ErrMissing) {
		t.Fatalf("deletion fence returned %v", err)
	}
}

// backend/database/daily_summaries.py:49-50 and :155-158.
func TestSharedAppliesTheRecapVisibilityRule(t *testing.T) {
	t.Parallel()
	docs := docstoretest.Open(t)
	cache := redistest.Open(t, os.Getenv)
	ctx := t.Context()
	public := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthNone}})
	store := usercontentstore.New(docs.Store, cache, clock.Fixed{}, nil)
	for name, tc := range map[string]struct {
		extra map[string]any
		want  error
	}{
		"visible":     {nil, nil},
		"suppressed":  {map[string]any{"suppressed": true}, nil}, // Python's recap rule does not read this field.
		"quarantined": {map[string]any{"pre_pairing_quarantined": true}, usercontent.ErrMissing},
		"reason":      {map[string]any{"home_hidden_reason": "pre_account_untrusted_capture"}, usercontent.ErrMissing},
		"hidden":      {map[string]any{"hidden": true}, usercontent.ErrMissing},
	} {
		row := map[string]any{"headline": "synthetic", "date": "2026-01-02", "visibility": "shared"}
		maps.Copy(row, tc.extra)
		id := name + "-" + public.Operation("test")
		if _, err := docs.Raw.Collection("users").Doc("owner").Collection("daily_summaries").Doc(id).Set(ctx, row); err != nil {
			t.Fatal(err)
		}
		if _, err := cache.Do(ctx, "SET", "daily-summary:"+id, "owner"); err != nil {
			t.Fatal(err)
		}
		if _, err := store.Shared(ctx, public, id); !errors.Is(err, tc.want) {
			t.Errorf("%s: err = %v, want %v", name, err, tc.want)
		}
	}
}

func TestSummaryRatingUsesLegacyDocumentID(t *testing.T) {
	t.Parallel()
	docs := docstoretest.Open(t)
	ctx := t.Context()
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: "owner"}})
	store := usercontentstore.New(docs.Store, nil, clock.Fixed{}, nil)
	if _, err := docs.Raw.Doc("users/owner/conversations/summary").Set(ctx, map[string]any{"id": "summary"}); err != nil {
		t.Fatal(err)
	}
	// Python's document_id_from_seed("memory_summarysummary").
	if _, err := docs.Raw.Doc("analytics/f848ba34-e564-438f-8ddf-c18d86987e25").Set(ctx, map[string]any{"uid": "owner", "value": 1}); err != nil {
		t.Fatal(err)
	}
	rating, err := store.SummaryRating(ctx, call, "summary")
	if err != nil || rating == nil || *rating != 1 {
		t.Fatalf("legacy summary rating = %v, err = %v", rating, err)
	}
	for _, fields := range []map[string]any{{"value": 1}, {"uid": 42, "value": 1}, {"uid": "other", "value": 1}} {
		if _, err := docs.Raw.Doc("analytics/f848ba34-e564-438f-8ddf-c18d86987e25").Set(ctx, fields); err != nil {
			t.Fatal(err)
		}
		if got, err := store.SummaryRating(ctx, call, "summary"); err != nil || got != nil {
			t.Fatalf("unverified owner returned %v, %v", got, err)
		}
	}
}

func TestChatFeedback(t *testing.T) {
	t.Parallel()
	docs := docstoretest.Open(t)
	ctx := t.Context()
	store := usercontentstore.New(docs.Store, nil, clock.Fixed{}, func() string { return "event" })
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: "owner"}})
	ref := docs.Raw.Doc("users/owner/messages/internal")
	if _, err := ref.Set(ctx, map[string]any{"id": "external", "chat_session_id": "session"}); err != nil {
		t.Fatal(err)
	}
	if err := store.ChatRating(ctx, call, usercontent.Rating{ID: "external", Value: -1, Reason: "too_verbose: synthetic comment"}); err != nil {
		t.Fatal(err)
	}
	message, err := ref.Get(ctx)
	if err != nil || message.Data()["rating"] != int64(-1) {
		t.Fatalf("message rating: %v", err)
	}
	event, err := docs.Raw.Doc("feedback_events/event").Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if data := event.Data(); data["reason"] != "too_verbose" || data["chat_session_id"] != "session" || data["comment"] != nil {
		t.Fatal("feedback event has the wrong projection")
	}
}

func TestChatReporting(t *testing.T) {
	t.Parallel()
	b := openSliceBBench(t)
	ctx := t.Context()
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: b.owner}})
	store := usercontentstore.New(b.docs.Store, nil, clock.Fixed{}, func() string { return "absent" })
	if err := store.ChatRating(ctx, call, usercontent.Rating{ID: "missing", Value: 1}); err != nil {
		t.Fatal(err)
	}
	for _, collection := range []string{"feedback_events", "analytics"} {
		rows, err := b.docs.Raw.Collection(collection).Documents(ctx).GetAll()
		if err != nil || len(rows) != 0 {
			t.Fatalf("missing message created %d %s rows: %v", len(rows), collection, err)
		}
	}
	b.setDoc(t, "users/"+b.owner+"/messages/id", map[string]any{"id": "rated", "plugin_id": "legacy", "metadata": `{"continuityKey":"notification:mentor:abcd1234"}`})
	if err := b.base.ChatRating(ctx, call, usercontent.Rating{ID: "rated", Value: 1, Version: "0.12.365"}); err != nil {
		t.Fatal(err)
	}
	rows, err := b.docs.Raw.Collection("analytics").Documents(ctx).GetAll()
	if err != nil || len(rows) != 1 {
		t.Fatalf("expected one analytics row: %d, %v", len(rows), err)
	}
	for _, row := range rows {
		data := row.Data()
		if data["message_id"] == "rated" && (data["notification_kind"] != "mentor" || data["app_id"] != "legacy" || data["app_build"] != "0.12.365") {
			t.Fatal("missing rating triage fields")
		}
	}
}

func TestPatchProfileInvalidatesAfterCommit(t *testing.T) {
	t.Parallel()
	b := openSliceBBench(t)
	const owner = "patch-owner"
	const key = "fs:v3:user_ai_profile:v1:b64:cGF0Y2gtb3duZXI"
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: owner}})
	b.setRedis(t, key, "stale")
	store := b.base.WithProfileCache(usercontentstore.ProfileCache{Enabled: true, GlobalVersion: "3"})
	patch := usercontent.Record{"profile_text": "new"}
	if _, err := store.PatchProfile(t.Context(), call, patch); err == nil {
		t.Fatal("absent owner accepted patch")
	}
	b.assertRedis(t, key, "stale", true)
	b.setDoc(t, "users/"+owner, map[string]any{"ai_user_profile": map[string]any{"source_memory_ids": []string{"old"}}})
	profile, err := store.PatchProfile(t.Context(), call, patch)
	if err != nil {
		t.Fatal(err)
	}
	if _, stale := profile["source_memory_ids"]; stale {
		t.Fatal("profile edit retained previous synthesis inputs")
	}
	b.assertRedis(t, key, "", false)
}

func TestRecapLearningSchemaAndOffset(t *testing.T) {
	t.Parallel()
	b := openSliceBBench(t)
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: b.owner}})
	path := "users/" + b.owner + "/daily_summaries/one"
	ctx := t.Context()
	b.setDoc(t, path, map[string]any{"date": "2026-01-01", "created_at": "invalid"})
	if _, err := b.base.Recap(ctx, call, "one"); !errors.Is(err, usercontent.ErrRecap) {
		t.Fatalf("malformed recap timestamp: %v", err)
	}
	for _, bad := range []any{nil, []any{map[string]any{"content": "missing id"}}, []any{map[string]any{"memory_id": "missing content"}}} {
		b.setDoc(t, path, map[string]any{"date": "2026-01-01", "memories_learned": bad})
		if _, err := b.base.Recap(ctx, call, "one"); !errors.Is(err, usercontent.ErrRecap) {
			t.Fatalf("malformed ref: %v", err)
		}
		if rows, err := b.base.Recaps(ctx, call, usercontent.Page{Limit: 1, Offset: 1}); err != nil || len(rows) != 0 {
			t.Fatalf("past last page: %v", err)
		}
	}
	b.setDoc(t, path, map[string]any{"memories_learned": []any{map[string]any{"memory_id": "m", "content": "example"}}})
	row, err := b.base.Recap(ctx, call, "one")
	refs, ok := row["memories_learned"].([]usercontent.Record)
	if err != nil || !ok || len(refs) != 1 || refs[0]["category"] != "" {
		t.Fatalf("missing default category: %v", err)
	}
}

func TestRecapPagesKeepWholeFloatCountsAndDurations(t *testing.T) {
	t.Parallel()
	b := openSliceBBench(t)
	ctx := t.Context()
	call := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: b.owner}})
	path := "users/" + b.owner + "/daily_summaries/"
	b.setDoc(t, path+"old", map[string]any{"date": "2026-01-01", "headline": "Older"})
	b.setDoc(t, path+"new", map[string]any{"date": "2026-01-02", "headline": "Train", "stats": map[string]any{"total_conversations": 1.0}, "conversation_refs": []any{map[string]any{"duration_seconds": 90.0}}})
	b.setDoc(t, path+"bad", map[string]any{"date": "2026-01-03", "stats": map[string]any{"total_conversations": 1.5}})
	for offset, want := range []string{"Train", "Older"} {
		rows, err := b.base.Recaps(ctx, call, usercontent.Page{Limit: 1, Offset: offset})
		if err != nil || len(rows) != 1 || rows[0]["headline"] != want {
			t.Fatalf("offset %d: %v, %v", offset, rows, err)
		}
	}
}

func TestSharedRecapStoredCounts(t *testing.T) {
	docs := docstoretest.Open(t)
	cache := redistest.Open(t, os.Getenv)
	ctx := t.Context()
	call := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthNone}})
	store := usercontentstore.New(docs.Store, cache, clock.Fixed{}, nil)
	id := redistest.Unique(t, "shared-")
	if _, err := cache.Do(ctx, "SET", "daily-summary:"+id, "owner"); err != nil {
		t.Fatal(err)
	}
	for _, value := range []any{"5", true} {
		row := map[string]any{"visibility": "shared", "stats": map[string]any{"total_conversations": value}}
		if _, err := docs.Raw.Doc("users/owner/daily_summaries/"+id).Set(ctx, row); err != nil {
			t.Fatal(err)
		}
		if _, err := store.Shared(ctx, call, id); !errors.Is(err, usercontent.ErrMissing) {
			t.Errorf("shared recap accepted %T count: %v", value, err)
		}
	}
}

func TestPeopleSigningRequiresMatchingDocumentID(t *testing.T) {
	docs := docstoretest.Open(t)
	ctx := t.Context()
	call := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: "owner"}})
	store := usercontentstore.New(docs.Store, nil, clock.Fixed{}, nil)
	store.PersonView = func(row map[string]any, _ string) (map[string]any, error) {
		return map[string]any{"id": row["id"], "speech_samples": []string{"owner/people_profiles/b/sample.wav"}}, nil
	}
	store.SampleURLs = func(_ context.Context, _ apix.Call, id string, _ []string) ([]string, error) {
		if id != "" {
			t.Fatalf("mismatched document authorized folder %q", id)
		}
		return []string{}, nil
	}
	if _, err := docs.Raw.Doc("users/owner/people/a").Set(ctx, map[string]any{"id": "b"}); err != nil {
		t.Fatal(err)
	}
	options := usercontent.PersonOptions{Speech: true}
	list, _, err := store.People(ctx, call, options)
	if err != nil || len(list) != 1 {
		t.Fatalf("list: %v, %v", list, err)
	}
	detail, err := store.Person(ctx, call, "a", options)
	if err != nil {
		t.Fatal(err)
	}
	for _, person := range []usercontent.Record{list[0], detail} {
		if paths, ok := person["speech_samples"].([]string); !ok || len(paths) != 0 {
			t.Fatal("mismatched person returned samples")
		}
	}
}
