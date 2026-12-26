package main

import (
	"bytes"
	"encoding/json"
	"mime/multipart"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// An upload apid admits must carry the facts Python sends workerd for the same upload.
// Without the v3 verdict the new recording stays a legacy card beside the built one.
func TestSyncUploadCaptureFacts(t *testing.T) {
	item := fixture(t, "split")
	const marker = "conversations_v3:client_capable:" + uploadOwner
	cohort := func(name string, member bool) map[string]any {
		return map[string]any{"cohorts": map[string]any{"prod": map[string]any{name: member}}}
	}
	for _, c := range []struct {
		name, platform, file string
		capable              bool
		cohorts              map[string]any
		v3                   bool
	}{
		{name: "capable owner", platform: " macOS ", capable: true, v3: true},
		{name: "no capable app", platform: "ios"},
		{name: "held out", platform: "android", capable: true, cohorts: cohort("conversations-v3-holdout", true)},
		{name: "cohort member", cohorts: cohort("conversations-v3", true), v3: true},
		{name: "other source", platform: "ios", file: "limitless", capable: true},
	} {
		t.Run(c.name, func(t *testing.T) {
			t.Setenv("CONVERSATIONS_V3", "on")
			t.Setenv("CONVERSATIONS_V3_STAGE", "all")
			f := openUpload(t)
			f.b.redis = redistest.Open(t, os.Getenv)
			unmark := func() {
				if _, err := f.b.redis.Do(t.Context(), "DEL", marker); err != nil {
					t.Fatal(err)
				}
			}
			unmark()
			if c.capable {
				if _, err := f.b.redis.Do(t.Context(), "SET", marker, "1"); err != nil {
					t.Fatal(err)
				}
				defer unmark()
			}
			if c.cohorts != nil {
				f.put(t, "rollout_cohorts/"+uploadOwner, c.cohorts)
			}
			f.bind(t)

			var body bytes.Buffer
			w := multipart.NewWriter(&body)
			for name, raw := range item.Files {
				if c.file != "" {
					name = strings.Replace(name, "omimobilebatch", c.file, 1)
				}
				part, err := w.CreateFormFile("files", name)
				if err != nil {
					t.Fatal(err)
				}
				if _, err = part.Write(raw); err != nil {
					t.Fatal(err)
				}
			}
			if err := w.Close(); err != nil {
				t.Fatal(err)
			}
			req := httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/v2/sync-local-files", &body)
			req.Header.Set("Content-Type", w.FormDataContentType())
			req.Header.Set("Authorization", apitest.Bearer(uploadOwner))
			if c.platform != "" {
				req.Header.Set("X-App-Platform", c.platform)
			}
			out := httptest.NewRecorder()
			f.handler.ServeHTTP(out, req)
			if out.Code != http.StatusAccepted {
				t.Fatalf("upload %d %s", out.Code, out.Body)
			}
			rows, err := f.b.audioPool.Query(t.Context(), `SELECT metadata FROM session_chunks`)
			if err != nil {
				t.Fatal(err)
			}
			defer rows.Close()
			chunks := 0
			for rows.Next() {
				var raw []byte
				var m session.Metadata
				if err = rows.Scan(&raw); err != nil {
					t.Fatal(err)
				}
				if err = json.Unmarshal(raw, &m); err != nil {
					t.Fatal(err)
				}
				chunks++
				if want := strings.ToLower(strings.TrimSpace(c.platform)); m.ClientPlatform != want || m.V3 != c.v3 {
					t.Errorf("platform %q v3 %t, want %q %t", m.ClientPlatform, m.V3, want, c.v3)
				}
			}
			if rows.Err() != nil || chunks != 2 {
				t.Fatalf("%d chunks: %v", chunks, rows.Err())
			}
		})
	}
}
