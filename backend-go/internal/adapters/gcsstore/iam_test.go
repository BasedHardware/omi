package gcsstore

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/screenframes"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/cloudhttp"
)

func TestIAMFramePair(t *testing.T) {
	ctx := t.Context()
	call := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Tenant: "owner"}})
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/v1/projects/-/serviceAccounts/sa@test:signBlob" || r.Header.Get("Authorization") != "Bearer access" {
			t.Error("unexpected IAM request")
		}
		var in struct {
			Payload []byte `json:"payload"`
		}
		if err := json.NewDecoder(r.Body).Decode(&in); err != nil || !strings.HasPrefix(string(in.Payload), "GOOG4-RSA-SHA256\n") {
			t.Error("invalid signing payload")
		}
		if err := json.NewEncoder(w).Encode(map[string][]byte{"signedBlob": []byte("sig")}); err != nil {
			t.Error(err)
		}
	}))
	defer server.Close()
	endpoint := cloudhttp.Config{HTTP: server.Client(), BaseURL: server.URL, Timeout: time.Second}
	now := time.Unix(1000, 0)
	s, err := NewWithIAM(Config{
		Endpoint: endpoint, Bucket: "images", Email: "sa@test",
		Clock: clock.Fixed{T: now}, Token: func(context.Context) (string, error) { return "access", nil },
	}, endpoint)
	if err != nil {
		t.Fatal(err)
	}
	pair, err := s.Sign(ctx, call, screenframes.Object{Owner: "owner", Conversation: "note", Key: "id"})
	if err != nil || !pair.ContentExpires.Equal(now.Add(time.Hour)) || pair.ContentExpires != pair.ThumbnailExpires {
		t.Fatal(pair, err)
	}
	if !strings.Contains(pair.Content, "/images/owner/note/id.jpg?") || !strings.Contains(pair.Thumbnail, "/images/owner/note/id_thumb.jpg?") {
		t.Fatal(pair)
	}
	short, err := s.SignGET(ctx, "sync", 15*time.Minute)
	if err != nil || !strings.Contains(short, "X-Goog-Expires=900&") {
		t.Fatal(short, err)
	}
}
