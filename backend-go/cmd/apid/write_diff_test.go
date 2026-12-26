package main

import (
	"bytes"
	"encoding/json"
	"io"
	"net/http"
	"os"
	"regexp"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/apiddiff"
)

func TestRecordedWriteValidation(t *testing.T) {
	for _, file := range []string{"writes.json", "extended.json"} {
		t.Run(file, func(t *testing.T) { replayWrites(t, file) })
	}
}

func replayWrites(t *testing.T, file string) {
	t.Helper()
	data, err := os.ReadFile("../../scripts/parity/" + file)
	if err != nil {
		t.Fatal(err)
	}
	var cases []struct {
		Status   int               `json:"status"`
		Method   string            `json:"method"`
		Target   string            `json:"target"`
		Headers  map[string]string `json:"headers"`
		Body     json.RawMessage   `json:"body"`
		Expected json.RawMessage   `json:"expected"`
	}
	if err := json.Unmarshal(data, &cases); err != nil || len(cases) == 0 {
		t.Fatalf("write corpus: %v", err)
	}
	base, token, _, _ := readFixture(t, nil, nil)
	client := &http.Client{Timeout: 5 * time.Second}
	defer client.CloseIdleConnections()
	for _, tc := range cases {
		t.Run(tc.Method+" "+tc.Target, func(t *testing.T) {
			req, err := http.NewRequestWithContext(t.Context(), tc.Method, base+tc.Target, http.NoBody)
			if err != nil {
				t.Fatal(err)
			}
			if !bytes.Equal(tc.Body, []byte("null")) {
				req.Body = io.NopCloser(bytes.NewReader(tc.Body))
				req.ContentLength = int64(len(tc.Body))
				req.Header.Set("Content-Type", "application/json")
			}
			req.Header.Set("Authorization", "Bearer "+token)
			for k, v := range tc.Headers {
				if v == "@admin" {
					v = os.Getenv("ADMIN_KEY")
				}
				req.Header.Set(k, v)
			}
			resp, err := client.Do(req)
			if err != nil {
				t.Fatal(err)
			}
			body, err := io.ReadAll(resp.Body)
			if closeErr := resp.Body.Close(); closeErr != nil {
				t.Error(closeErr)
			}
			if err != nil {
				t.Fatal(err)
			}
			py := apiddiff.Response{Body: tc.Expected, Status: tc.Status, Media: "application/json"}
			if tc.Status == 500 {
				var message string
				if err := json.Unmarshal(tc.Expected, &message); err != nil {
					t.Fatal(err)
				}
				py.Body = []byte(message)
				py.Media = "text/plain; charset=utf-8"
			}
			got := apiddiff.Response{Body: body, Status: resp.StatusCode, Media: resp.Header.Get("Content-Type")}
			if diff := apiddiff.Compare(py, got); len(diff) > 0 {
				t.Fatalf("%d: %v", resp.StatusCode, diff)
			}
		})
	}
}

func TestRecordedCreates(t *testing.T) {
	data, err := os.ReadFile("../../scripts/parity/creates.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases []struct {
		Target   string          `json:"target"`
		Body     json.RawMessage `json:"body"`
		Expected json.RawMessage `json:"expected"`
		Document json.RawMessage `json:"document"`
	}
	if err = json.Unmarshal(data, &cases); err != nil || len(cases) != 4 {
		t.Fatalf("creates: %v", err)
	}
	docs := map[string]map[string]any{"folders/many0": {"id": "many0", "name": "Fixture", "order": 0, "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z"}}
	base, token, bench, owner := readFixture(t, docs, nil)
	for _, tc := range cases {
		t.Run(tc.Target, func(t *testing.T) {
			req, err := http.NewRequestWithContext(t.Context(), http.MethodPost, base+tc.Target, bytes.NewReader(tc.Body))
			if err != nil {
				t.Fatal(err)
			}
			req.Header.Set("Authorization", "Bearer "+token)
			req.Header.Set("Content-Type", "application/json")
			start := time.Now().Add(-time.Second)
			resp, err := http.DefaultClient.Do(req)
			if err != nil {
				t.Fatal(err)
			}
			body, err := io.ReadAll(resp.Body)
			if closeErr := resp.Body.Close(); closeErr != nil {
				t.Error(closeErr)
			}
			if err != nil {
				t.Fatal(err)
			}
			var reply struct {
				ID      string `json:"id"`
				Created string `json:"created_at"`
			}
			if err = json.Unmarshal(body, &reply); err != nil {
				t.Fatal(err)
			}
			pattern := "^goal_[0-9a-f]{12}$"
			if tc.Target != "/v1/goals" {
				pattern = "^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
			}
			if !regexp.MustCompile(pattern).MatchString(reply.ID) {
				t.Fatalf("invalid generated id %q", reply.ID)
			}
			stamp, err := time.Parse(time.RFC3339Nano, reply.Created)
			if err != nil || stamp.Before(start) || stamp.After(time.Now()) {
				t.Fatalf("unexpected creation time %q", reply.Created)
			}
			snap, err := bench.Raw.Doc(owner + strings.ReplaceAll(tc.Target[3:], "-", "_") + "/" + reply.ID).Get(t.Context())
			if err != nil {
				t.Fatal(err)
			}
			fields := snap.Data()
			for _, name := range []string{"created_at", "updated_at"} {
				stored, ok := fields[name].(time.Time)
				if !ok || !stored.Equal(stamp.Truncate(time.Microsecond)) {
					t.Fatalf("%s differs from response", name)
				}
				fields[name] = reply.Created
			}
			doc, err := json.Marshal(fields)
			if err != nil {
				t.Fatal(err)
			}
			replace := strings.NewReplacer("@id", reply.ID, "@time", reply.Created)
			compareCreate(t, replace.Replace(string(tc.Expected)), body, resp.StatusCode)
			compareCreate(t, replace.Replace(string(tc.Document)), doc, 200)
		})
	}
}

func compareCreate(t *testing.T, want string, got []byte, status int) {
	t.Helper()
	if diff := apiddiff.Compare(apiddiff.Response{Status: 200, Media: "application/json", Body: []byte(want)}, apiddiff.Response{Status: status, Media: "application/json", Body: got}); len(diff) > 0 {
		t.Errorf("create mismatch %v", diff)
	}
}
