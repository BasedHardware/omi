package speakerstore

import (
	"encoding/base64"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"net/url"
	"slices"
	"sync/atomic"
	"testing"
	"time"

	"google.golang.org/api/iamcredentials/v1"
	"google.golang.org/api/option"
	"google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func TestGCSSignedURLMatchesPythonV4(t *testing.T) {
	const email = "speaker-fixture@example.invalid"
	const bucket = "sample-bucket"
	const prefix = owner + "/additional_profile_recordings/"
	const object = prefix + "a +#é.wav"
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		switch r.Method + " " + r.URL.Path {
		case "GET /b/" + bucket + "/o/" + object:
			writeProvider(t, w, `{"name":"`+object+`"}`)
		case "GET /b/" + bucket + "/o/" + prefix + "missing":
			w.WriteHeader(http.StatusNotFound)
		case "GET /b/" + bucket + "/o":
			if r.URL.Query().Get("prefix") != prefix {
				t.Errorf("list prefix = %q", r.URL.Query().Get("prefix"))
			}
			if r.URL.Query().Get("pageToken") == "" {
				writeProvider(t, w, `{"items":[{"name":"`+object+`"}],"nextPageToken":"next"}`)
			} else {
				writeProvider(t, w, `{"items":[{"name":"`+prefix+`b.wav"}]}`)
			}
		case "POST /v1/projects/-/serviceAccounts/" + email + ":signBlob":
			checkSigningInput(t, r)
			writeProvider(t, w, `{"signedBlob":"dGVzdC1zaWduYXR1cmU="}`)
		default:
			t.Errorf("unexpected %s %s", r.Method, r.URL.Path)
			w.WriteHeader(http.StatusBadRequest)
		}
	}))
	defer server.Close()
	opts := []option.ClientOption{option.WithEndpoint(server.URL + "/"), option.WithoutAuthentication()}
	gcs, err := storage.NewService(t.Context(), opts...)
	if err != nil {
		t.Fatal(err)
	}
	iam, err := iamcredentials.NewService(t.Context(), opts...)
	if err != nil {
		t.Fatal(err)
	}
	b := GCSObjects{Storage: gcs, IAM: iam, Bucket: bucket, SignerEmail: email, Clock: clock.Fixed{T: frozenTime()}}
	if exists, callErr := b.Exists(t.Context(), object); callErr != nil || !exists {
		t.Fatalf("Exists = %v, %v", exists, callErr)
	}
	if exists, callErr := b.Exists(t.Context(), prefix+"missing"); callErr != nil || exists {
		t.Fatalf("missing Exists = %v, %v", exists, callErr)
	}
	if paths, callErr := b.List(t.Context(), prefix); callErr != nil || !slices.Equal(paths, []string{object, prefix + "b.wav"}) {
		t.Fatalf("List = %v, %v", paths, callErr)
	}
	signed, err := b.SignGET(t.Context(), object, time.Hour)
	if err != nil {
		t.Fatal(err)
	}
	parsed, err := url.Parse(signed)
	if err != nil || parsed.Host != "storage.googleapis.com" || parsed.Path != "/"+bucket+"/"+object ||
		parsed.Query().Get("X-Goog-Expires") != "3600" || parsed.Query().Get("X-Goog-Signature") != "746573742d7369676e6174757265" {
		t.Fatalf("signed URL = %s (%v)", signed, err)
	}
}

func checkSigningInput(t *testing.T, r *http.Request) {
	t.Helper()
	var wire iamcredentials.SignBlobRequest
	if err := json.NewDecoder(r.Body).Decode(&wire); err != nil {
		t.Error(err)
		return
	}
	payload, err := base64.StdEncoding.DecodeString(wire.Payload)
	// google.cloud.storage._signing.generate_signed_url_v4 with the same fixed clock and object.
	const want = "GOOG4-RSA-SHA256\n20260102T030405Z\n20260102/auto/storage/goog4_request\n" +
		"f2dcf4e562557070b632b19832c2c27ab5c9806ea5f088830e652f48780046b7"
	if err != nil || string(payload) != want {
		t.Errorf("signBlob payload = %q (%v), want %q", payload, err, want)
	}
}

func writeProvider(t *testing.T, w http.ResponseWriter, body string) {
	t.Helper()
	if _, err := fmt.Fprint(w, body); err != nil {
		t.Error(err)
	}
}

func TestConversationVisibilityUsesDefaultPythonFlags(t *testing.T) {
	now := frozenTime()
	decision := fields{"verdict": "discard", "decided_by": "rule", "reason": "filler_only"}
	for _, tc := range []struct {
		name string
		row  fields
		want bool
	}{
		{name: "keeps processing", row: fields{"status": "processing"}, want: true},
		{name: "failed", row: fields{"status": "failed"}},
		{name: "deleted even if curated", row: fields{"deleted": true, "starred": true}},
		{name: "discarded", row: fields{"discarded": true}},
		{name: "early even if curated", row: fields{"pre_pairing_quarantined": true, "starred": true}},
		{name: "early by its reason", row: fields{"home_hidden_reason": "pre_account_untrusted_capture"}},
		{name: "recording", row: fields{"recording": true}},
		{name: "dream duplicate", row: fields{"dream_duplicate_of": "source"}},
		{name: "bridge pending", row: fields{"sync_bridge_pending": fields{"expires_at": now.Unix() + 1}}},
		{name: "bridge expired", row: fields{"sync_bridge_pending": fields{"expires_at": now.Unix() - 1}}, want: true},
		{name: "rule discard", row: fields{"status": "completed", "relevance_decision": decision}},
		{name: "curated rule discard", row: fields{"status": "completed", "relevance_decision": decision, "user_title": "Custom"}, want: true},
		{name: "short batch settling", row: fields{"status": "completed", "record_lane_owner": "batch_sync_v1", "started_at": now.Add(-40 * time.Second), "finished_at": now}},
		{name: "old minimum", row: fields{"status": "completed", "structured": fields{"title_provenance": "server_minimum"}, "finished_at": now.Add(-3 * time.Hour)}, want: true},
	} {
		if got := New(nil, true).visible(tc.row, now); got != tc.want {
			t.Errorf("%s = %v, want %v", tc.name, got, tc.want)
		}
	}
	if !New(nil, false).visible(fields{"status": "completed", "summary_blocked_reason": "content_below_floor"}, now) {
		t.Fatal("visibility did not honor the configured settling flag")
	}
}

func TestSampleDeleteRetry(t *testing.T) {
	var calls atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodDelete || r.URL.Path != "/b/test/o/person/sample.wav" {
			t.Error("unexpected request")
		}
		switch calls.Add(1) {
		case 1:
			w.WriteHeader(http.StatusServiceUnavailable)
		case 2:
			w.WriteHeader(http.StatusNotFound)
		default:
			w.WriteHeader(http.StatusForbidden)
		}
	}))
	defer server.Close()
	client, err := storage.NewService(t.Context(), option.WithEndpoint(server.URL+"/"), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	objects := GCSObjects{Bucket: "test", Storage: client, Clock: clock.Fixed{}}
	if err = objects.Delete(t.Context(), "person/sample.wav"); err != nil || calls.Load() != 2 {
		t.Fatalf("retry: %v (%d attempts)", err, calls.Load())
	}
	if err = objects.Delete(t.Context(), "person/sample.wav"); err == nil || calls.Load() != 3 {
		t.Fatal("expected permanent failure")
	}
}

func TestRetractionAfterSourceChanged(t *testing.T) {
	for _, pool := range []any{nil, []any{}} {
		row := fields{"speech_samples": []any{"current.wav"}, "person_voice_confirmations": pool, "speech_sample_source": fields{"conversation_id": "new", "segment_ids": []any{"a"}}}
		update := fields{}
		paths, err := retract(row, "old", map[string]bool{"a": true}, update)
		if err != nil || len(paths) != 0 || len(update) != 0 {
			t.Fatalf("changed source: %v %v %v", paths, update, err)
		}
	}
}

func TestVoiceBinding(t *testing.T) {
	got := voiceAAD("speaker-recurring-voice", "u<&>", "a\x7f\x01é😀\n")
	if string(got) != `["speaker-recurring-voice",1,"u<&>","a\u007f\u0001\u00e9\ud83d\ude00\n"]` {
		t.Fatalf("unexpected binding %s", got)
	}
}
