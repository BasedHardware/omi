package main

import (
	"encoding/json"
	"io"
	"mime"
	"net"
	"net/http"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/apiddiff"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestRecordedReads(t *testing.T) {
	data, err := os.ReadFile("../../scripts/parity/reads.json")
	if err != nil {
		t.Fatal(err)
	}
	var recorded struct {
		Docs  map[string]map[string]any `json:"docs"`
		Cases []struct {
			Media  string          `json:"media"`
			Admin  bool            `json:"admin"`
			Cache  string          `json:"cache"`
			Target string          `json:"target"`
			Status int             `json:"status"`
			Body   json.RawMessage `json:"body"`
		} `json:"cases"`
	}
	if err = json.Unmarshal(data, &recorded); err != nil || len(recorded.Cases) == 0 {
		t.Fatalf("read corpus: %v", err)
	}
	revisions := make(map[string]string)
	base, token, _, _ := readFixture(t, recorded.Docs, revisions)
	client := &http.Client{Timeout: 5 * time.Second}
	defer client.CloseIdleConnections()
	for _, tc := range recorded.Cases {
		t.Run(tc.Target, func(t *testing.T) {
			req, err := http.NewRequestWithContext(t.Context(), http.MethodGet, base+tc.Target, http.NoBody)
			if err != nil {
				t.Fatal(err)
			}
			req.Header.Set("Authorization", "Bearer "+token)
			if tc.Admin {
				req.Header.Set("X-Admin-Key", os.Getenv("ADMIN_KEY"))
			}
			resp, err := client.Do(req)
			if err != nil {
				t.Fatal(err)
			}
			defer func() {
				if closeErr := resp.Body.Close(); closeErr != nil {
					t.Error(closeErr)
				}
			}()
			body, err := io.ReadAll(resp.Body)
			if err != nil {
				t.Fatal(err)
			}
			media, _, err := mime.ParseMediaType(resp.Header.Get("Content-Type"))
			if err != nil {
				t.Fatal(err)
			}
			expected := string(tc.Body)
			for marker, stamp := range revisions {
				expected = strings.ReplaceAll(expected, marker, stamp)
			}
			if tc.Media == "text/plain" {
				if err := json.Unmarshal(tc.Body, &expected); err != nil {
					t.Fatal(err)
				}
			} else {
				tc.Media = "application/json"
			}
			py := apiddiff.Response{Body: []byte(expected), Status: tc.Status, Media: tc.Media, CacheControl: tc.Cache}
			goReply := apiddiff.Response{Body: body, Status: resp.StatusCode, Media: media, CacheControl: resp.Header.Get("Cache-Control")}
			diff := apiddiff.Compare(py, goReply)
			if len(diff) > 0 {
				t.Errorf("Python %d vs Go %d: %v", tc.Status, resp.StatusCode, diff)
			}
		})
	}
}

func readFixture(t *testing.T, docs map[string]map[string]any, revisions map[string]string) (string, string, docstoretest.Bench, string) {
	t.Helper()
	bench := docstoretest.Open(t)
	redis := redistest.Config(t, os.Getenv)
	host, port, err := net.SplitHostPort(redis.Addr)
	if err != nil {
		t.Fatal(err)
	}
	t.Setenv("OMI_ENV_STAGE", "local")
	t.Setenv("ADMIN_KEY", redistest.Unique(t, "local-admin-"))
	t.Setenv("REDIS_DB_HOST", host)
	t.Setenv("REDIS_DB_PORT", port)
	t.Setenv("REDIS_DB_PASSWORD", redis.Password)
	t.Setenv("FIRESTORE_PROJECT", strings.Split(bench.Raw.Doc("test/doc").Path, "/")[1])
	t.Setenv("APID_DATABASE_URL", audioDatabase(t))
	t.Setenv("ENCRYPTION_SECRET", strings.Repeat("x", 32))
	uid := redistest.Unique(t, "reader-")
	keys, token := firebaseFixture(t, os.Getenv("FIRESTORE_PROJECT"), uid)
	t.Setenv("APID_FIREBASE_JWKS_FILE", keys)
	owner := "users/" + uid
	if _, err = bench.Raw.Doc(owner).Set(t.Context(), map[string]any{"uid": uid}); err != nil {
		t.Fatal(err)
	}
	for path, fields := range docs {
		if strings.HasPrefix(path, "import_jobs/") {
			if fields["uid"] == nil {
				fields["uid"] = uid
			}
		} else {
			path = owner + "/" + path
			for _, name := range []string{"created_at", "updated_at", "started_at", "finished_at"} {
				if raw, ok := fields[name].(string); ok {
					fields[name], err = time.Parse(time.RFC3339, raw)
					if err != nil {
						t.Fatal(err)
					}
				}
			}
		}
		result, writeErr := bench.Raw.Doc(path).Set(t.Context(), fields)
		if writeErr != nil {
			t.Fatal(writeErr)
		}
		if id, ok := strings.CutPrefix(path, owner+"/conversations/"); ok {
			revisions["@revision/"+id] = result.UpdateTime.UTC().Format("2006-01-02T15:04:05.000000Z")
		}
	}
	api, _ := startSelected(t, &batch{}, "all", "--allowlist=action-items,appscatalog,chat-sessions,conversations,desktop-prompts,edge,folders,goals,insights,integrations,mcp-hosted,phone-calls,screen-frames,staged-tasks,synchttp-status-poll,telemetry,user-content,user-migration,user-notifications,users,userstail,workstreams")
	return "http://" + api.String(), token, bench, owner
}
