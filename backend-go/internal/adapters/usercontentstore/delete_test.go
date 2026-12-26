package usercontentstore_test

import (
	"context"
	"errors"
	"maps"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/usercontentstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/usercontent"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

type sliceBBench struct {
	docs  docstoretest.Bench
	cache *redisx.Client
	base  *usercontentstore.Store
	owner string
	now   time.Time
}

func openSliceBBench(t *testing.T) sliceBBench {
	t.Helper()
	b := sliceBBench{
		docs: docstoretest.Open(t), cache: redistest.Open(t, os.Getenv),
		owner: "fixture-" + uuid.NewString(), now: time.Date(2026, 1, 2, 3, 4, 5, 0, time.UTC),
	}
	b.base = usercontentstore.New(b.docs.Store, b.cache, clock.Fixed{T: b.now}, nil)
	return b
}

func (b sliceBBench) setDoc(t *testing.T, path string, fields map[string]any) {
	t.Helper()
	if _, err := b.docs.Raw.Doc(path).Set(t.Context(), fields); err != nil {
		t.Fatal(err)
	}
}

func (b sliceBBench) setRedis(t *testing.T, key, value string) {
	t.Helper()
	if _, err := b.cache.Do(t.Context(), "SET", key, value); err != nil {
		t.Fatal(err)
	}
}

func (b sliceBBench) assertRedis(t *testing.T, key, want string, exists bool) {
	t.Helper()
	got, found, err := b.cache.Get(t.Context(), key)
	if err != nil || found != exists || got != want {
		t.Fatalf("Redis %s = %q (exists=%v), want %q (exists=%v): %v", key, got, found, want, exists, err)
	}
}

type removeShareFunc func(context.Context, string, string) error

func (f removeShareFunc) RemoveIfOwner(ctx context.Context, owner, summaryID string) error {
	return f(ctx, owner, summaryID)
}

func TestDeleteRecapCommitsBeforeOwnerConditionalShareCleanup(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name, index, wantIndex string
		recap                  map[string]any
		err                    error
	}{
		{"private", "", "", map[string]any{"visibility": "private"}, nil},
		{"shared belongs to owner", "self", "", map[string]any{"visibility": "shared"}, nil},
		{"shared belongs to another owner", "another", "another", map[string]any{"visibility": "shared"}, nil},
		{"missing", "self", "self", nil, usercontent.ErrMissing},
		{"empty Python recap", "self", "self", map[string]any{}, usercontent.ErrMissing},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			b := openSliceBBench(t)
			id := uuid.NewString()
			path := "users/" + b.owner + "/daily_summaries/" + id
			key := "daily-summary:" + id
			indexOwner := func(value string) string {
				if value == "self" {
					return b.owner
				}
				return value
			}
			if tc.recap != nil {
				b.setDoc(t, path, tc.recap)
			}
			if tc.index != "" {
				b.setRedis(t, key, indexOwner(tc.index))
			}
			cleanup := usercontentstore.RedisRecapShareIndex{Cache: b.cache}
			var calls int
			store := usercontentstore.NewSliceB(b.base, usercontentstore.SliceBConfig{ShareIndex: removeShareFunc(
				func(ctx context.Context, owner, summaryID string) error {
					calls++
					if owner != b.owner || summaryID != id || b.docs.Exists(t, path) {
						t.Fatal("share cleanup received the wrong owner or ran before commit")
					}
					return cleanup.RemoveIfOwner(ctx, owner, summaryID)
				})})
			err := store.DeleteRecap(t.Context(), apitest.CallForTest(t, b.owner), id)
			if !errors.Is(err, tc.err) || (calls == 1) != (tc.err == nil) {
				t.Fatalf("delete error=%v, cleanup calls=%d", err, calls)
			}
			b.assertRedis(t, key, indexOwner(tc.wantIndex), tc.wantIndex != "")
			if _, err := b.base.Shared(t.Context(), apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthNone}}), id); !errors.Is(err, usercontent.ErrMissing) {
				t.Fatalf("the shared route exposed the deleted or absent recap: %v", err)
			}
		})
	}
}

func TestDeleteRecapMissingSharePortAndPostCommitFailure(t *testing.T) {
	t.Parallel()
	b := openSliceBBench(t)
	id := uuid.NewString()
	path := "users/" + b.owner + "/daily_summaries/" + id
	b.setDoc(t, path, map[string]any{"visibility": "shared"})
	b.setRedis(t, "daily-summary:"+id, b.owner)
	call := apitest.CallForTest(t, b.owner)
	store := usercontentstore.NewSliceB(b.base, usercontentstore.SliceBConfig{})
	if err := store.DeleteRecap(t.Context(), call, id); !errors.Is(err, usercontent.ErrUnavailable) || !b.docs.Exists(t, path) {
		t.Fatalf("missing share port changed the recap or returned %v", err)
	}
	failure := errors.New("share index unavailable")
	store = usercontentstore.NewSliceB(b.base, usercontentstore.SliceBConfig{ShareIndex: removeShareFunc(
		func(context.Context, string, string) error { return failure },
	)})
	if err := store.DeleteRecap(t.Context(), call, id); !errors.Is(err, failure) || b.docs.Exists(t, path) {
		t.Fatalf("share failure rolled back Firestore or returned %v", err)
	}
	b.assertRedis(t, "daily-summary:"+id, b.owner, true)
	if _, err := b.base.Shared(t.Context(), apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthNone}}), id); !errors.Is(err, usercontent.ErrMissing) {
		t.Fatalf("stale index exposed recap: %v", err)
	}
}

func TestDeleteProfileKeepsOtherFieldsAndHonorsCachePolicy(t *testing.T) {
	t.Parallel()
	b := openSliceBBench(t)
	const owner = "uid-test-users"
	const path = "users/" + owner
	const key = "fs:v2:user_ai_profile:v1:b64:dWlkLXRlc3QtdXNlcnM"
	call := apitest.CallForTest(t, owner)
	enabled := usercontentstore.NewSliceB(b.base, usercontentstore.SliceBConfig{ProfileCache: usercontentstore.ProfileCache{Enabled: true, GlobalVersion: "2"}})
	disabled := usercontentstore.NewSliceB(b.base, usercontentstore.SliceBConfig{})
	b.setRedis(t, key, "old")
	if err := enabled.DeleteProfile(t.Context(), call); !errors.Is(err, usercontent.ErrMissing) {
		t.Fatalf("absent owner returned %v", err)
	}
	b.assertRedis(t, key, "old", true)
	b.setDoc(t, path, map[string]any{"ai_user_profile": map[string]any{"profile_text": "synthetic"}, "keep": "value"})
	if err := disabled.DeleteProfile(t.Context(), call); err != nil {
		t.Fatal(err)
	}
	b.assertRedis(t, key, "old", true)
	snap, err := b.docs.Raw.Doc(path).Get(t.Context())
	if err != nil || len(snap.Data()) != 1 || snap.Data()["keep"] != "value" {
		t.Fatalf("profile delete changed unrelated fields or failed: %v", err)
	}
	if err := enabled.DeleteProfile(t.Context(), call); err != nil {
		t.Fatalf("profile already absent: %v", err)
	}
	b.assertRedis(t, key, "", false)
	b.setDoc(t, path, map[string]any{"ai_user_profile": map[string]any{"profile_text": "synthetic"}})
	calls := 0
	noRedis := usercontentstore.New(b.docs.Store, nil, clock.Fixed{T: b.now}, nil)
	degraded := usercontentstore.NewSliceB(noRedis, usercontentstore.SliceBConfig{
		ProfileCache: usercontentstore.ProfileCache{Enabled: true, InvalidationError: func() { calls++ }},
	})
	if err := degraded.DeleteProfile(t.Context(), call); err != nil || calls != 1 {
		t.Fatalf("best-effort invalidation returned %v and observed %d failures", err, calls)
	}
}

func TestSliceBDeletesRespectDestructiveGate(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name   string
		update map[string]any
		code   int
	}{
		{"running", nil, 409},
		{"old unresolved", map[string]any{"remote_inflight": true, "started_at": time.Unix(0, 0), "expires_at": time.Unix(10, 0)}, 409},
		{"obsolete external writer", map[string]any{"kind": "external_data_write"}, 200},
		{"expired", map[string]any{"expires_at": time.Unix(10, 0)}, 200},
		{"stale", map[string]any{"started_at": time.Unix(0, 0)}, 200},
		{"completed", map[string]any{"state": "completed"}, 200},
		{"failed", map[string]any{"state": "failed"}, 200},
		{"malformed", map[string]any{"token": ""}, 503},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			b := openSliceBBench(t)
			parent := "users/" + b.owner
			recap := parent + "/daily_summaries/" + b.owner
			b.setDoc(t, parent, map[string]any{"keep": true, "ai_user_profile": map[string]any{"synthetic": true}})
			b.setDoc(t, recap, map[string]any{"visibility": "shared"})
			b.setRedis(t, "daily-summary:"+b.owner, b.owner)
			gate := map[string]any{"uid": b.owner, "token": "synthetic", "kind": "account_deletion", "started_at": b.now,
				"state": "running", "schema_version": "legal_hold_deletion_gate.v1"}
			maps.Copy(gate, tc.update)
			b.setDoc(t, "legal_hold_deletion_gates/"+b.owner, gate)
			index := usercontentstore.RedisRecapShareIndex{Cache: b.cache}
			store := usercontentstore.NewSliceB(b.base, usercontentstore.SliceBConfig{ShareIndex: index})
			kit := mountEmulatorSliceB(t, b, store)
			for _, path := range []string{"/v1/users/daily-summaries/" + b.owner, "/v1/users/ai-profile"} {
				want := tc.code
				if tc.code == 200 && strings.HasSuffix(path, "/ai-profile") {
					want = 204
				}
				got := emulatorRequest(t, kit, http.MethodDelete, path, "", b.owner)
				if got.Code != want {
					t.Fatalf("%s: got %d %s want %d", path, got.Code, got.Body, want)
				}
				if want == 409 && (got.Header().Get("Retry-After") != "2" || strings.TrimSpace(got.Body.String()) != `{"detail":"account_gate_busy"}`) {
					t.Fatalf("wrong gate refusal: %s %q", got.Body, got.Header().Get("Retry-After"))
				}
			}
			snap, err := b.docs.Raw.Doc(parent).Get(t.Context())
			if err != nil || (snap.Data()["ai_user_profile"] != nil) != (tc.code != 200) ||
				b.docs.Exists(t, recap) != (tc.code != 200) {
				t.Fatalf("wrong Firestore state after gate result: %v", err)
			}
			if tc.code == 200 {
				b.assertRedis(t, "daily-summary:"+b.owner, "", false)
			} else {
				b.assertRedis(t, "daily-summary:"+b.owner, b.owner, true)
			}
		})
	}
}

func TestSliceBDeletesRecheckAccountDeletionMarker(t *testing.T) {
	t.Parallel()
	b := openSliceBBench(t)
	b.docs.Mark(t, b.owner, map[string]any{"wipe_status": "in_progress"})
	parent := "users/" + b.owner
	recap := parent + "/daily_summaries/recap"
	b.setDoc(t, parent, map[string]any{"ai_user_profile": map[string]any{"synthetic": true}})
	b.setDoc(t, recap, map[string]any{"visibility": "shared"})
	store := usercontentstore.NewSliceB(b.base, usercontentstore.SliceBConfig{ShareIndex: usercontentstore.RedisRecapShareIndex{Cache: b.cache}})
	call := apitest.CallForTest(t, b.owner)
	if err := store.DeleteRecap(t.Context(), call, "recap"); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("recap deletion skipped marker: %v", err)
	}
	if err := store.DeleteProfile(t.Context(), call); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("profile deletion skipped marker: %v", err)
	}
	if !b.docs.Exists(t, recap) {
		t.Fatal("recap missing after refused delete")
	}
	snap, err := b.docs.Raw.Doc(parent).Get(t.Context())
	if err != nil || snap.Data()["ai_user_profile"] == nil {
		t.Fatalf("profile missing after refused delete: %v", err)
	}
}

func mountEmulatorSliceB(t *testing.T, b sliceBBench, store *usercontentstore.SliceBStore) *apitest.Kit {
	t.Helper()
	kit, err := apitest.Mount(usercontent.SliceBUnit(store, store), apitest.Deps{ActivityHook: apitest.IgnoreActivity,
		Gate: emulatorMarkerReader{b.docs.Store}, Limiter: apitest.Unlimited{},
	})
	if err != nil {
		t.Fatal(err)
	}
	return kit
}

type emulatorMarkerReader struct{ docs *docstore.Store }

func (g emulatorMarkerReader) Status(ctx context.Context, owner string) (apix.Marker, error) {
	fields, err := g.docs.ReadDeletionMarker(ctx, owner)
	return apix.Marker{Exists: fields != nil, Status: fields["wipe_status"]}, err
}

func emulatorRequest(t *testing.T, kit *apitest.Kit, method, path, body, owner string) *httptest.ResponseRecorder {
	t.Helper()
	req := httptest.NewRequestWithContext(t.Context(), method, path, strings.NewReader(body))
	if owner != "" {
		req.Header.Set("Authorization", apitest.Bearer(owner))
	}
	req.Header.Set("Content-Type", "application/json")
	got := httptest.NewRecorder()
	kit.Handler().ServeHTTP(got, req)
	return got
}

func TestMarkerFailureRecap(t *testing.T) {
	b := openSliceBBench(t)
	b.setDoc(t, "users/"+b.owner+"/daily_summaries/r", list("conversation_refs", "id", "a/b"))
	u := usercontent.Unit(usercontent.Ports{Recaps: b.base, Ratings: b.base, Usage: b.base, Profiles: b.base, People: b.base}, clock.Fixed{T: b.now})
	k, err := apitest.Mount(u, apitest.Deps{ActivityHook: apitest.IgnoreActivity, Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	if err != nil {
		t.Fatal(err)
	}
	w := emulatorRequest(t, k, "GET", "/v1/users/daily-summaries/r", "", b.owner)
	if w.Code != 503 || w.Header().Get("Retry-After") != "2" || !strings.Contains(w.Body.String(), "Conversation temporarily unavailable") {
		t.Fatalf("%d %s", w.Code, w.Body.String())
	}
}
