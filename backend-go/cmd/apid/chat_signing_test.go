package main

import (
	"encoding/base64"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"
	"google.golang.org/api/iamcredentials/v1"
	"google.golang.org/api/option"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

const (
	signingBucket = "omi-chat-files-test"
	signingEmail  = "apid-test@sample-project.iam.gserviceaccount.com"
)

func TestChatSigningConfig(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name, enabled, bucket, email string
		on, refused                  bool
	}{
		{name: "nothing set"},
		{name: "explicitly off", enabled: "false"},
		{name: "off with a bucket serves Python's cache", bucket: signingBucket},
		{name: "on", enabled: "true", bucket: signingBucket, email: signingEmail, on: true},
		{name: "default compute account", enabled: "true", bucket: signingBucket, email: "1234-compute@developer.gserviceaccount.com", on: true},
		{name: "on without bucket", enabled: "true", email: signingEmail, refused: true},
		{name: "on with blank bucket", enabled: "true", bucket: " ", email: signingEmail, refused: true},
		{name: "on without email", enabled: "true", bucket: signingBucket, refused: true},
		{name: "on with a person's email", enabled: "true", bucket: signingBucket, email: "someone@example.invalid", refused: true},
		{name: "email that changes the IAM path", enabled: "true", bucket: signingBucket, email: "x/../" + signingEmail, refused: true},
		{name: "email while off", bucket: signingBucket, email: signingEmail, refused: true},
		{name: "email while explicitly off", enabled: "false", bucket: signingBucket, email: signingEmail, refused: true},
		{name: "not a boolean", enabled: "yes", bucket: signingBucket, email: signingEmail, refused: true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			env := map[string]string{"CHAT_THUMBNAIL_SIGNING_ENABLED": tc.enabled, "BUCKET_CHAT_FILES": tc.bucket,
				"CHAT_THUMBNAIL_SIGNER_EMAIL": tc.email}
			cfg, err := chatSigningConfig(func(name string) string { return env[name] })
			if (err != nil) != tc.refused || cfg.Enabled != tc.on {
				t.Fatalf("config = %+v, %v", cfg, err)
			}
		})
	}
}

func setSigning(t *testing.T, enabled, bucket, email string) {
	t.Helper()
	t.Setenv("CHAT_THUMBNAIL_SIGNING_ENABLED", enabled)
	t.Setenv("BUCKET_CHAT_FILES", bucket)
	t.Setenv("CHAT_THUMBNAIL_SIGNER_EMAIL", email)
}

func TestHalfConfiguredChatSigningRefusesTheUnit(t *testing.T) {
	setSigning(t, "true", signingBucket, "")
	if _, err := (&batch{}).chats(); err == nil {
		t.Fatal("chats() built with half a signer")
	}
}

// TestChatThumbnailSigning serves reconcile through the unit apid mounts, against a stub of the
// IAM Credentials API.
func TestChatThumbnailSigning(t *testing.T) {
	docs := docstoretest.Open(t)
	redis := redistest.Open(t, os.Getenv)
	for _, tc := range []struct {
		name      string
		enabled   bool
		iamStatus int
		thumbnail string // %s is the caller's uid
		cachedFor time.Duration

		status  int
		signed  bool // answers a URL apid signed
		cached  bool // answers the cached URL
		calls   int32
		refused float64
	}{
		{name: "signs", enabled: true, thumbnail: "%s/a b.png", status: 200, signed: true, calls: 1},
		{name: "signs over an expiring URL", enabled: true, thumbnail: "%s/a b.png", cachedFor: 47 * time.Hour, status: 200, signed: true, calls: 1},
		{name: "reuses a fresh URL", enabled: true, thumbnail: "%s/a b.png", cachedFor: 100 * time.Hour, status: 200, cached: true},
		{name: "never signs another user's path", enabled: true, thumbnail: "x%s/a b.png", status: 200},
		{name: "never signs a traversal", enabled: true, thumbnail: "%s/../other/a b.png", status: 200},
		{name: "refuses without the IAM grant", enabled: true, iamStatus: 403, thumbnail: "%s/a b.png", status: 503, calls: 1, refused: 1},
		{name: "disabled refuses", thumbnail: "%s/a b.png", status: 503, refused: 1},
		{name: "disabled serves Python's URL", thumbnail: "%s/a b.png", cachedFor: 100 * time.Hour, status: 200, cached: true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			owner := fmt.Sprintf("chat-signing-%d", time.Now().UnixNano())
			var calls atomic.Int32
			iam := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				calls.Add(1)
				if want := "/v1/projects/-/serviceAccounts/" + signingEmail + ":signBlob"; r.Method != http.MethodPost || r.URL.Path != want {
					t.Errorf("IAM call = %s %s", r.Method, r.URL.Path)
				}
				var wire iamcredentials.SignBlobRequest
				if err := json.NewDecoder(r.Body).Decode(&wire); err != nil {
					t.Error(err)
				}
				if payload, err := base64.StdEncoding.DecodeString(wire.Payload); err != nil || !strings.HasPrefix(string(payload), "GOOG4-RSA-SHA256\n") {
					t.Errorf("payload = %q, %v", payload, err)
				}
				w.Header().Set("Content-Type", "application/json")
				if tc.iamStatus != 0 {
					w.WriteHeader(tc.iamStatus)
				}
				if _, err := fmt.Fprint(w, `{"signedBlob":"dGVzdA=="}`); err != nil {
					t.Error(err)
				}
			}))
			defer iam.Close()
			if tc.enabled {
				setSigning(t, "true", signingBucket, signingEmail)
			} else {
				setSigning(t, "", signingBucket, "")
			}
			key := "urls:chat_files/" + signingBucket + "/" + owner + "/a b.png"
			const cachedURL = "https://storage.googleapis.com/from-python"
			if tc.cachedFor > 0 {
				if err := redis.SetEX(t.Context(), key, cachedURL, tc.cachedFor); err != nil {
					t.Fatal(err)
				}
			}
			if _, err := docs.Raw.Doc("users/"+owner+"/messages/m").Set(t.Context(), map[string]any{
				"id": "m", "created_at": time.Now(), "text": "synthetic", "sender": "human", "type": "text", "plugin_id": nil,
				"metadata": `{"attachments":[{"thumbnail":"` + fmt.Sprintf(tc.thumbnail, owner) + `"}]}`,
			}); err != nil {
				t.Fatal(err)
			}
			b := &batch{docs: docs.Store, redis: redis, metrics: prometheus.NewRegistry(),
				iamOptions: []option.ClientOption{option.WithEndpoint(iam.URL + "/"), option.WithoutAuthentication()}}
			unit, err := b.chats()
			if err != nil {
				t.Fatal(err)
			}
			req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/v2/desktop/messages/reconcile", nil)
			req.Header.Set("Authorization", apitest.Bearer(owner))
			out := httptest.NewRecorder()
			apitest.Open(t, unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}}).Handler().ServeHTTP(out, req)
			if out.Code != tc.status || calls.Load() != tc.calls || unsignedRefusals(t, b) != tc.refused {
				t.Fatalf("answer = %d %s, %d IAM calls, %v refusals", out.Code, out.Body, calls.Load(), unsignedRefusals(t, b))
			}
			stored, _, err := redis.Get(t.Context(), key)
			if err != nil {
				t.Fatal(err)
			}
			if tc.status != http.StatusOK {
				if stored != "" {
					t.Fatalf("a refusal cached %q", stored)
				}
				return
			}
			got := servedThumbnail(t, out.Body.Bytes())
			switch {
			case tc.signed:
				u, err := url.Parse(got)
				if err != nil || u.Host != "storage.googleapis.com" || u.Path != "/"+signingBucket+"/"+owner+"/a b.png" {
					t.Fatalf("signed URL = %q, %v", got, err)
				}
				q := u.Query()
				if q.Get("X-Goog-Expires") != "518400" || q.Get("X-Goog-Signature") != "74657374" || !strings.HasPrefix(q.Get("X-Goog-Credential"), signingEmail+"/") {
					t.Fatalf("signed query = %v", q)
				}
				if stored != got {
					t.Fatalf("cached %q, served %q", stored, got)
				}
			case tc.cached:
				if got != cachedURL {
					t.Fatalf("thumbnail = %q", got)
				}
			case got != "":
				t.Fatalf("unowned thumbnail = %q", got)
			}
		})
	}
}

func servedThumbnail(t *testing.T, body []byte) string {
	t.Helper()
	var page struct {
		Messages []struct {
			Metadata string `json:"metadata"`
		} `json:"messages"`
	}
	if err := json.Unmarshal(body, &page); err != nil || len(page.Messages) != 1 {
		t.Fatalf("page = %s, %v", body, err)
	}
	var meta struct {
		Attachments []struct {
			Thumbnail string `json:"thumbnail"`
		} `json:"attachments"`
	}
	if err := json.Unmarshal([]byte(page.Messages[0].Metadata), &meta); err != nil || len(meta.Attachments) != 1 {
		t.Fatalf("metadata = %q, %v", page.Messages[0].Metadata, err)
	}
	return meta.Attachments[0].Thumbnail
}

func unsignedRefusals(t *testing.T, b *batch) float64 {
	t.Helper()
	families, err := b.metrics.Gather()
	if err != nil {
		t.Fatal(err)
	}
	for _, f := range families {
		if f.GetName() == "omi_apid_chat_thumbnail_unsigned_total" {
			return f.GetMetric()[0].GetCounter().GetValue()
		}
	}
	t.Fatal("refusal counter is not registered")
	return 0
}
