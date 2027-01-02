package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"maps"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	identity "google.golang.org/api/identitytoolkit/v1"
	"google.golang.org/api/option"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestBatchAuthorities(t *testing.T) {
	t.Parallel()
	for _, test := range []string{"paid", "substantial", "transient", "cached", "cached_renewal", "cached_consent", "photo", "bad_photo_flag", "correction", "assigned", "basic", "bad_limits", "bad_provider", "manual", "uncertain", "trial", "renewal", "custom", "mapping", "auth", "no_identity", "revoked_consent", "revoked_byok", "revoked_funding", "revoked_timezone", "revoked_name", "preclaim_consent", "disabled", "mismatch", "consent", "missing", "plus", "expired", "promo", "ambiguous", "held", "people", "action_items", "dream_vocabulary", "integrations", "screen_activity", "meetings", "language", "calendar", "unknown_speaker", "policy"} {
		t.Run(test, func(t *testing.T) { runBatchProof(t, "authority_"+test) })
	}
}

func fundedUser(now time.Time) map[string]any {
	return map[string]any{"language": "en", "time_zone": "UTC", "data_protection_level": "standard", "private_cloud_sync_enabled": true,
		"subscription": map[string]any{"plan": "unlimited_v2", "status": "active", "current_period_end": now.Add(24 * time.Hour).Unix()}}
}

func seedBatchAuthority(t *testing.T, name string, db docstoretest.Bench, s session.Session, user, source, segment map[string]any) bool {
	t.Helper()
	sub, ok := user["subscription"].(map[string]any)
	if !ok {
		t.Fatal("bad subscription fixture")
	}
	switch name {
	case "authority_bad_photo_flag":
		source["has_photos"] = map[string]any{}
	case "authority_photo":
		if _, err := db.Raw.Doc("users/"+s.UID+"/conversations/"+s.ConversationID+"/photos/p").Set(t.Context(), map[string]any{"id": "p"}); err != nil {
			t.Fatal(err)
		}
	case "authority_substantial":
		var lines []string
		for i := range 9 {
			lines = append(lines, fmt.Sprintf("We reviewed sample %d and agreed to send the final report on Tuesday.", i))
		}
		segment["text"] = strings.Join(lines, " ")
	case "authority_basic":
		sub["plan"] = "basic"
	case "authority_bad_limits":
		sub["limits"] = map[string]any{"transcription_seconds": "unknown"}
	case "authority_bad_provider":
		sub["provider"] = "unknown"
	case "authority_manual":
		source["manual_end"] = true
	case "authority_uncertain":
		segment["text"] = "We can talk later about whether the expected report will be ready this week."
	case "authority_trial":
		sub["status"] = "trialing"
	case "authority_renewal":
		user["stripe_renewal_state"] = map[string]any{"cancel_at_period_end": true}
	case "authority_consent":
		delete(user, "private_cloud_sync_enabled")
	case "authority_missing":
		delete(user, "subscription")
	case "authority_plus":
		sub["plan"] = "plus"
	case "authority_expired":
		sub["current_period_end"] = int64(1)
	case "authority_promo":
		user["subscription_promo"] = map[string]any{}
	case "authority_ambiguous":
		user["byok"] = map[string]any{"active": "unknown"}
	case "authority_held":
		source["processing_deferred"] = true
	case "authority_language":
		user["language"] = "multi"
	case "authority_calendar":
		source["calendar_meeting_context"] = map[string]any{"title": "Review"}
	case "authority_unknown_speaker":
		segment["owner_confidence"] = 0.98
	case "authority_people", "authority_meetings", "authority_integrations", "authority_screen_activity", "authority_action_items", "authority_dream_vocabulary":
		collection := strings.TrimPrefix(name, "authority_")
		if _, err := db.Raw.Doc("users/"+s.UID+"/"+collection+"/current").Set(t.Context(), map[string]any{"id": "current"}); err != nil {
			t.Fatal(err)
		}
	}
	switch name {
	case "authority_paid", "authority_substantial", "authority_photo", "authority_correction", "authority_assigned":
		projectedBatch(t, name, source, segment)
	}
	switch name {
	case "authority_paid", "authority_substantial", "authority_transient", "authority_cached", "authority_cached_renewal", "authority_cached_consent":
		return false
	}
	return strings.HasPrefix(name, "authority_") && !strings.HasPrefix(name, "authority_revoked_")
}

// Use the real Conversation.model_dump defaults and the standard compressed
// JSON list format of batchconv.sealField, including empty corrections.
func projectedBatch(t *testing.T, name string, source, segment map[string]any) {
	t.Helper()
	data, err := os.ReadFile("../../internal/adapters/finalizationdocs/testdata/enrichment_authority.json")
	var fixture map[string]struct {
		Defaults map[string]any `json:"defaults"`
	}
	if err != nil || json.Unmarshal(data, &fixture) != nil {
		t.Fatal("missing model defaults")
	}
	maps.Copy(source, fixture["python"].Defaults)
	turns, ok := source["transcript_segments"].([]any)
	if !ok || len(turns) != 1 {
		t.Fatal("missing projected turn")
	}
	turn, ok := turns[0].(map[string]any)
	if !ok {
		t.Fatal("malformed projected turn")
	}
	turn["text"] = segment["text"]
	switch name {
	case "authority_photo", "authority_substantial":
		delete(source, "has_photos")
		turn["speaker_match_source"], turn["speaker_identity_status"] = "batch_vendor", "no_match"
	case "authority_correction":
		source["user_corrections"] = []any{map[string]any{"text": "edit"}}
	case "authority_assigned":
		turn["person_id"] = "person1"
	}
	for _, key := range []string{"transcript_segments", "user_corrections"} {
		raw, err := json.Marshal(source[key])
		if err != nil {
			t.Fatal(err)
		}
		source[key], err = (crypt.Codec{}).ProtectJSON("fixture-owner17", raw, false)
		if err != nil {
			t.Fatal(err)
		}
		source[key+"_compressed"] = true
	}
}

func testBatchAuthorities(t *testing.T, name string, s session.Session, db docstoretest.Bench, user map[string]any) batchAuthorities {
	t.Helper()
	redis := redistest.Open(t, os.Getenv)
	if name == "authority_custom" || name == "authority_mapping" {
		key := "user:" + s.UID + ":preferred_app"
		if name == "authority_mapping" {
			key = "conversation:" + s.ConversationID + ":meeting_id"
		}
		if _, err := redis.Do(t.Context(), "SET", key, "custom"); err != nil {
			t.Fatal(err)
		}
		t.Cleanup(func() {
			if _, err := redis.Del(context.Background(), key); err != nil {
				t.Error(err)
			}
		})
	}
	var calls atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var body struct {
			LocalID []string `json:"localId"`
		}
		if r.URL.Path != "/v1/projects/demo/accounts:lookup" || json.NewDecoder(r.Body).Decode(&body) != nil || len(body.LocalID) != 1 || body.LocalID[0] != s.UID {
			t.Error("unexpected identity lookup")
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		if name == "authority_auth" {
			w.WriteHeader(http.StatusServiceUnavailable)
			return
		}
		uid, display := s.UID, "Alex Example"
		if name == "authority_mismatch" {
			uid = "different-owner"
		}
		call := calls.Add(1)
		if strings.HasPrefix(name, "authority_cached") && call > 2 {
			t.Error("cached result repeated an external profile lookup")
			w.WriteHeader(http.StatusServiceUnavailable)
			return
		}
		if name == "authority_transient" && (call == 2 || call == 3) {
			w.WriteHeader(http.StatusServiceUnavailable)
			return
		}
		if call == 1 && name == "authority_preclaim_consent" || call >= 2 && strings.HasPrefix(name, "authority_revoked_") {
			switch name {
			case "authority_revoked_byok":
				user["byok"] = map[string]any{"active": true, "last_seen_at": time.Now()}
			case "authority_revoked_funding":
				delete(user, "subscription")
			case "authority_revoked_timezone":
				user["time_zone"] = "America/New_York"
			case "authority_revoked_name":
				display = "Jamie"
			default:
				user["private_cloud_sync_enabled"] = false
			}
			if _, err := db.Raw.Doc("users/"+s.UID).Set(r.Context(), user); err != nil {
				t.Error(err)
			}
		}
		if _, err := fmt.Fprintf(w, `{"users":[{"localId":%q,"displayName":%q,"disabled":%t}]}`, uid, display, name == "authority_disabled"); err != nil {
			t.Error(err)
		}
	}))
	t.Cleanup(server.Close)
	client, err := identity.NewService(t.Context(), option.WithEndpoint(server.URL+"/"), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	a := batchAuthorities{identity: client, project: "demo", preferences: redis, shapedMode: "on", packetMode: "off", openLoops: "true", ownerGuard: "true"}
	if name == "authority_no_identity" {
		a.identity = nil
	}
	if name == "authority_policy" {
		a.packetMode = ""
	}
	return a
}

func checkFundedPrompt(t *testing.T, r *http.Request, start time.Time, fixture string) {
	t.Helper()
	var req struct {
		Messages []struct {
			Role    string `json:"role"`
			Content string `json:"content"`
		} `json:"messages"`
	}
	if json.NewDecoder(r.Body).Decode(&req) != nil || len(req.Messages) != 2 || req.Messages[0].Role != "system" || req.Messages[1].Role != "user" {
		t.Error("unexpected provider messages")
		return
	}
	var oracle map[string]struct {
		Prompt string `json:"prompt"`
	}
	data, err := os.ReadFile("../../internal/adapters/finalizationdocs/testdata/enrichment_authority.json")
	if err != nil || json.Unmarshal(data, &oracle) != nil {
		t.Error("missing Python authority fixture")
		return
	}
	body := strings.NewReplacer(start.Format("2006-01-02T15:04:05-07:00"), "<start>", start.Format("Mon 2 Jan 2006, 15:04 UTC"), "<local>").Replace(req.Messages[1].Content)
	if fmt.Sprintf("%x", sha256.Sum256([]byte(req.Messages[0].Content+"\x00"+body))) != oracle[fixture].Prompt {
		t.Error("provider messages differ from Python")
	}
}
