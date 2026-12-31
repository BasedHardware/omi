package devapistore_test

import (
	"errors"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/devapistore"
	"github.com/BasedHardware/omi/backend-go/internal/api/developer"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestCredentialMetadataDoesNotDiscloseSecretsOrOtherOwners(t *testing.T) {
	t.Parallel()
	fs := docstoretest.Open(t)
	s := devapistore.New(fs.Store, clock.System{}, 0)
	seed(t, fs, "dev_api_keys/key-1", developer.Document{
		"user_id": "uid-test-owner", "name": "omi_dev_" + strings.Repeat("a", 32),
		"key_prefix": "omi_dev_" + strings.Repeat("b", 32), "hashed_key": strings.Repeat("c", 64),
		"scopes": []any{}, "id": "untrusted-id",
	})
	seed(t, fs, "dev_api_keys/other-key", developer.Document{"user_id": "uid-test-other"})
	call := testCall(t, "uid-test-owner")
	if other, err := s.CallingKey(t.Context(), testCall(t, "uid-test-other")); err == nil || other != nil {
		t.Fatal("foreign credential returned")
	}
	item, err := s.CallingKey(t.Context(), call)
	if err != nil {
		t.Fatal(err)
	}
	if item["id"] != "key-1" || item["name"] != "Legacy Developer API key" || item["key_prefix"] != "omi_dev_legacy" ||
		item["hashed_key"] != nil || item["user_id"] != nil {
		t.Fatalf("unexpected metadata: %v", item)
	}
	if created, ok := item["created_at"].(time.Time); !ok || !created.After(time.Unix(0, 0)) {
		t.Fatal("legacy credential should use snapshot creation time")
	}
	legacy, ok := item["scopes"].([]string)
	if !ok || len(legacy) != 4 {
		t.Fatalf("introspection should project legacy effective scopes: %#v", item["scopes"])
	}
	items, err := s.ListKeys(t.Context(), call, false)
	if err != nil || len(items) != 1 || items[0]["id"] != "key-1" {
		t.Fatalf("inventory: %v, %v", items, err)
	}
	scopes, ok := items[0]["scopes"].([]string)
	if !ok || scopes == nil || len(scopes) != 0 {
		t.Fatalf("inventory must preserve explicit empty scopes: %#v", items[0]["scopes"])
	}
}

func TestScreenCursorBindsOwnerAndFilterAndKeepsTheTieBreak(t *testing.T) {
	t.Parallel()
	fs := docstoretest.Open(t)
	s := devapistore.New(fs.Store, clock.System{}, 0)
	app := "Éditor <🙂>"
	for _, id := range []string{"a", "b"} {
		seed(t, fs, "users/uid-test-owner/screen_activity/"+id, developer.Document{
			"timestamp": "2026-12-11 11:00:00.000", "appName": app, "ocrText": "fixture", "deviceName": "private",
		})
	}
	call := testCall(t, "uid-test-owner")
	start := time.Date(2026, 12, 11, 0, 0, 0, 0, time.UTC)
	end := start.Add(24*time.Hour - time.Microsecond)
	q := developer.ScreenQuery{Limit: 1, App: &app, Start: &start, End: &end}
	rows, next, err := s.Screen(t.Context(), call, q)
	if err != nil || len(rows) != 1 || rows[0]["id"] != "a" || next == nil || rows[0]["deviceName"] != nil {
		t.Fatalf("first page %v, cursor %v, error %v", rows, next, err)
	}
	// Recorded with the released Python encoder for these date and app filters.
	pythonCursor := "eyJ2IjoxLCJrIjoiZGV2ZWxvcGVyX3NjcmVlbl9hY3Rpdml0eSIsInUiOiJ1aWQtdGVzdC1vd25lciIsInAiOnsidHMiOiIyMDI2LTEyLTExIDExOjAwOjAwLjAwMCIsImlkIjoiYSIsImFwcCI6Ilx1MDBjOWRpdG9yIDxcdWQ4M2RcdWRlNDI-In0sImYiOiIzNzgwNjJkMzU5OTYwOTU4In0"
	if *next != pythonCursor {
		t.Fatalf("Go cursor %q differs from Python cursor %q", *next, pythonCursor)
	}
	q.Cursor = &pythonCursor
	rows, next, err = s.Screen(t.Context(), call, q)
	if err != nil || len(rows) != 1 || rows[0]["id"] != "b" || next != nil {
		t.Fatalf("next page %v, cursor %v, error %v", rows, next, err)
	}
	if _, _, err := s.Screen(t.Context(), testCall(t, "uid-test-other"), q); err == nil {
		t.Fatal("another account accepted the cursor")
	}
	tampered := "!" + pythonCursor[1:]
	changed := q
	changed.Cursor = &tampered
	if _, _, err := s.Screen(t.Context(), call, changed); err == nil {
		t.Fatal("malformed cursor accepted")
	}
	q.App = nil
	if _, _, err := s.Screen(t.Context(), call, q); err == nil {
		t.Fatal("changed filter accepted the cursor")
	}
}

func TestMemoryGrantIsPerKeyAndRequiresDefaultRead(t *testing.T) {
	t.Parallel()
	fs := docstoretest.Open(t)
	s := devapistore.New(fs.Store, clock.System{}, 0)
	path := "users/uid-test-owner/memory_control/app_key_memory_grants"
	call := testCall(t, "uid-test-owner")
	for _, trial := range []struct {
		enabled, defaultRead bool
		key, want            string
	}{
		{true, true, "key-2", "missing_app_key_scope_grant"},
		{false, true, "key-1", "app_key_scope_grant_disabled"},
		{true, false, "key-1", "missing_default_read_grant"},
		{true, true, "key-1", ""},
	} {
		seed(t, fs, path, developer.Document{"grants": developer.Document{"developer_api": developer.Document{
			"apps": developer.Document{"developer_api": developer.Document{"keys": developer.Document{
				trial.key: developer.Document{"enabled": trial.enabled, "scopes": []string{"memories.read"}, "default_read": trial.defaultRead},
			}}},
		}}})
		got, err := s.MemoryGrant(t.Context(), call)
		if err != nil || got != trial.want {
			t.Fatalf("grant = %q, error = %v, want %q", got, err, trial.want)
		}
	}
}

func TestRecapPagingUsesReadableRowsAndPeopleDropsDismissedProfiles(t *testing.T) {
	t.Parallel()
	fs := docstoretest.Open(t)
	s := devapistore.New(fs.Store, clock.System{}, 0)
	const owner = "uid-test-owner"
	seed(t, fs, "users/"+owner+"/daily_summaries/bad", developer.Document{"date": "2026-12-11", "headline": 123})
	seed(t, fs, "users/"+owner+"/daily_summaries/dec10", developer.Document{"id": "dec10", "date": "2026-12-10", "headline": "Test day"})
	seed(t, fs, "users/"+owner+"/daily_summaries/dec09", developer.Document{"id": "dec09", "date": "2026-12-09", "headline": "Earlier day"})
	call := testCall(t, owner)
	limited := devapistore.New(fs.Store, clock.System{}, 2)
	if _, err := limited.Summaries(t.Context(), call, developer.SummaryQuery{Offset: 1, Limit: 1}); err == nil {
		t.Fatal("malformed and skipped rows must both consume the recap budget")
	}
	rows, err := s.Summaries(t.Context(), call, developer.SummaryQuery{Limit: 1, Offset: 1})
	if err != nil || len(rows) != 1 || rows[0]["id"] != "dec09" {
		t.Fatalf("recaps = %v, error = %v", rows, err)
	}
	if _, summaryErr := s.Summary(t.Context(), call, "bad"); summaryErr == nil {
		t.Fatal("invalid recap served")
	}
	seed(t, fs, "users/"+owner+"/people/a", developer.Document{"name": "Visible", "speech_sample_transcripts": []string{"1", "2", "3", "4", "5", "6"},
		"speech_sample_audio": "private"})
	seed(t, fs, "users/"+owner+"/people/b", developer.Document{"name": "Dismissed", "is_dismissed": true})
	rows, err = s.People(t.Context(), call)
	if err != nil || len(rows) != 1 {
		t.Fatalf("people = %v, error = %v", rows, err)
	}
	samples, ok := rows[0]["speech_sample_transcripts"].([]any)
	if !ok || len(samples) != 5 || rows[0]["speech_sample_audio"] != nil || rows[0]["name"] != "Visible" {
		t.Fatalf("people projection = %v", rows)
	}
}

func seed(t *testing.T, fs docstoretest.Bench, path string, doc developer.Document) {
	t.Helper()
	if _, err := fs.Raw.Doc(path).Set(t.Context(), doc); err != nil {
		t.Fatal(err)
	}
}

func testCall(t *testing.T, uid string) apix.Call {
	t.Helper()
	return apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{
		Class: apix.AuthDevAPIKey, Tenant: uid, RateKey: "dev:" + uid + ":developer_api:key-1",
	}})
}

func TestCredentialInventoryRespectsDeletion(t *testing.T) {
	t.Parallel()
	fs := docstoretest.Open(t)
	s := devapistore.New(fs.Store, clock.System{}, 0)
	call := testCall(t, "uid-test-owner")
	seed(t, fs, "mcp_api_keys/mine", developer.Document{"user_id": call.Tenant(), "name": "mine", "voice_inbox": developer.Document{
		"mode": "webhook", "webhook_url": "https://agent.example.com/omi", "webhook_secret": "ciphertext",
	}})
	seed(t, fs, "mcp_api_keys/other", developer.Document{"user_id": "other", "name": "other"})
	items, err := s.ListKeys(t.Context(), call, true)
	if err != nil || len(items) != 1 || items[0]["id"] != "mine" {
		t.Fatalf("MCP inventory: %v %v", items, err)
	}
	if inbox, ok := items[0]["voice_inbox"].(developer.Document); !ok || inbox["mode"] != "webhook" || inbox["ready"] != true || len(inbox) != 4 {
		t.Fatalf("voice inbox: %v", items[0]["voice_inbox"])
	}
	fs.Mark(t, call.Tenant(), map[string]any{"wipe_status": "pending"})
	for _, mcp := range []bool{true, false} {
		if rows, err := s.ListKeys(t.Context(), call, mcp); err == nil || rows != nil {
			t.Fatal("inventory allowed after deletion marker")
		}
	}
}

func TestProfileAndCallingKeyRefuseDeletionAfterAdmission(t *testing.T) {
	t.Parallel()
	fs := docstoretest.Open(t)
	s := devapistore.New(fs.Store, clock.System{}, 0)
	call := testCall(t, "uid-test-owner")
	seed(t, fs, "users/"+call.Tenant(), developer.Document{"ai_user_profile": developer.Document{"profile_text": "private"}})
	seed(t, fs, "dev_api_keys/key-1", developer.Document{"user_id": call.Tenant()})
	if profile, err := s.Profile(t.Context(), call); err != nil || profile["profile_text"] != "private" {
		t.Fatalf("profile before deletion: %v, %v", profile, err)
	}
	if key, err := s.CallingKey(t.Context(), call); err != nil || key["id"] != "key-1" {
		t.Fatalf("key before deletion: %v, %v", key, err)
	}
	fs.Mark(t, call.Tenant(), map[string]any{"wipe_status": "pending"})
	if profile, err := s.Profile(t.Context(), call); !errors.Is(err, docstore.ErrOwnerDeleting) || profile != nil {
		t.Errorf("profile after deletion marker: %v, %v", profile, err)
	}
	if key, err := s.CallingKey(t.Context(), call); !errors.Is(err, docstore.ErrOwnerDeleting) || key != nil {
		t.Errorf("key after deletion marker: %v, %v", key, err)
	}
}
