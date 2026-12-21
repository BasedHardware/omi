package main

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestDirectMobileNegotiationAndFlag(t *testing.T) {
	b := docstoretest.Open(t)
	raw := strings.Replace(batchPath, "pcm16", "opus", 1) + "&audio_custody=1&capture_receipts=1&conversation_timeout=30&stt_service=soniox&vad_gate=enabled&speaker_auto_assign=enabled&create_speakers=true&include_speech_profile=false"
	r := httptest.NewRequestWithContext(t.Context(), http.MethodGet, raw, nil)
	r.Header.Set("Authorization", "Bearer token")
	r.Header.Set("X-App-Platform", "iOS")
	r.Header.Set("X-Device-Id-Hash", "abcdef01")
	if _, ok := directQuery(r); !ok {
		t.Fatal("mobile handshake excluded")
	}
	req, ok := mobileRequest("owner", r)
	if !ok || req.Platform != "ios" || req.Timeout != 120*time.Second || !req.Shared {
		t.Fatal("mobile request")
	}
	if enrolled(t.Context(), b.Store, "owner", "ios") {
		t.Fatal("absent rule admitted")
	}
	fields := map[string]any{"active": true, "surfaces": []string{"mobile"}, "platforms": []string{"ios"}, "rollout_percentage": 100, "deny_uids": []string{"denied"}}
	if _, err := b.Raw.Doc("omi_flags/shared_capture_receipts").Set(t.Context(), fields); err != nil {
		t.Fatal(err)
	}
	if !enrolled(t.Context(), b.Store, "owner", "ios") || enrolled(t.Context(), b.Store, "owner", "android") || enrolled(t.Context(), b.Store, "denied", "ios") {
		t.Fatal("incorrect eligibility")
	}
	r.Header.Add("X-Device-Id-Hash", "12345678")
	if _, ok := mobileRequest("owner", r); ok {
		t.Fatal("ambiguous device")
	}
	r.Header.Set("X-Device-Id-Hash", "abcdef01")
	r.URL.RawQuery = strings.Replace(r.URL.RawQuery, "capture_receipts=1", "capture_receipts=0", 1)
	if _, ok := mobileRequest("owner", r); ok {
		t.Fatal("missing negotiation")
	}
}

func TestDirectSettingsFailClosed(t *testing.T) {
	for name, value := range map[string]string{
		"FIRESTORE_EMULATOR_HOST": "", "LISTEN_BATCH_RECONNECT_ENABLED": "true", "LISTEN_FINALIZATION_DISPATCH_MODE": "cloud_tasks", "AUDIO_DURABLE_OUTBOX_ENABLED": "true",
		"AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED": "true", "LIVE_PRIVACY_LEASE": "off", "LIVE_PRIVACY_LEASE_SERVE_UID_SHA256S": "", "LIVE_PRIVACY_LEASE_SERVE_PERCENT": "0",
		"DIRECTORY_ROUTING_MODE": "off", "ACCOUNT_CUTOVER_ENFORCEMENT": "off", "FIRESTORE_PROJECT": "based-hardware", "FIRESTORE_DATABASE_ID": "omi-uc1",
		"OMI_FLAGS_FIRESTORE_PROJECT": "based-hardware", "OMI_FLAGS_FIRESTORE_DATABASE": "omi-flags", "REDIS_DB_HOST": "localhost", "REDIS_DB_PORT": "6379",
		"ENCRYPTION_SECRET": strings.Repeat("a", 32), "BUCKET_PRIVATE_CLOUD_SYNC": "private", "BUCKET_AUDIO_CANONICAL_REGIONAL": "regional",
		"AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT": "20", "HOSTED_PUSHER_API_URL": "https://pusher", "PUSHER_SHARED_SECRET": "test-only",
	} {
		t.Setenv(name, value)
	}
	cfg, ok := directSettings("based-hardware")
	if !ok || cfg.service.Pusher.String() != "wss://pusher/v1/trigger/listen" {
		t.Fatal("missing valid adapter configuration")
	}
	for name, value := range map[string]string{"FIRESTORE_DATABASE_ID": "(default)", "LIVE_PRIVACY_LEASE": "serve", "BUCKET_AUDIO_CANONICAL_REGIONAL": "private", "PUSHER_SHARED_SECRET": "", "AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT": "NaN", "ACCOUNT_CUTOVER_ENFORCEMENT": "true", "HOSTED_PUSHER_API_URL": "http://user@host"} {
		t.Run(name, func(t *testing.T) {
			t.Setenv(name, value)
			if _, ok := directSettings("based-hardware"); ok {
				t.Fatal("unsafe configuration admitted")
			}
		})
	}
	s, _, err := newServer(config{modelPath: "missing", directPercent: 100}, nil)
	if err != nil || s.model != nil {
		t.Fatal("missing direct model affected proxy availability")
	}
}

func TestDirectPushdRoutingRequiresFinalizationAndCohort(t *testing.T) {
	t.Setenv("LISTEN_PUSHD_ROUTE_MODE", "serve")
	t.Setenv("LISTEN_PUSHD_ROUTE_MODE_SERVE_UID_SHA256S", "")
	t.Setenv("LISTEN_PUSHD_ROUTE_MODE_SERVE_PERCENT", "100")
	t.Setenv("LISTEN_LOCAL_BYOK_FINALIZATION_ENABLED", "true")
	t.Setenv("LISTEN_EXTERNAL_FINALIZATION_NOTICE_ENABLED", "false")
	if pushdSelected("owner") {
		t.Fatal("no external notice")
	}
	t.Setenv("LISTEN_EXTERNAL_FINALIZATION_NOTICE_ENABLED", "true")
	if !pushdSelected("owner") {
		t.Fatal("full eligible cohort")
	}
	t.Setenv("LISTEN_PUSHD_ROUTE_MODE_SERVE_PERCENT", "0")
	if pushdSelected("owner") {
		t.Fatal("zero is off")
	}
	t.Setenv("LISTEN_PUSHD_ROUTE_MODE_SERVE_PERCENT", "100")
	t.Setenv("LISTEN_PUSHD_ROUTE_MODE", "shadow")
	if pushdSelected("owner") {
		t.Fatal("shadow cannot serve")
	}
}
