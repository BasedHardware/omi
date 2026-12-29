package pushdapps

import (
	"bytes"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"testing"
	"time"

	"golang.org/x/oauth2"

	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

type integrationCase struct {
	UID     string `json:"uid"`
	Path    string `json:"path"`
	Request struct {
		Headers map[string]string `json:"headers"`
		JSON    map[string]any    `json:"json"`
		SHA256  string            `json:"sha256"`
	} `json:"request"`
	Response  json.RawMessage `json:"response"`
	Duplicate json.RawMessage `json:"duplicate"`
	Status    int             `json:"status"`
}

// The recorder executes each request against backend-sync and compares its
// effects with the direct Python pusher call before emitting the fixture.
func TestPythonIntegrationHandoff(t *testing.T) {
	t.Parallel()
	data, err := os.ReadFile("../../../cmd/pushd/testdata/apps.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases []integrationCase
	if err = json.Unmarshal(data, &cases); err != nil || len(cases) == 0 {
		t.Fatal(err)
	}
	for _, tc := range cases {
		t.Run(tc.UID, func(t *testing.T) {
			t.Parallel()
			sendRecorded(t, tc, tc.Response)
			if tc.Duplicate != nil {
				sendRecorded(t, tc, tc.Duplicate)
			}
		})
	}
}

func sendRecorded(t *testing.T, tc integrationCase, reply json.RawMessage) {
	t.Helper()
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost || r.URL.RequestURI() != tc.Path || r.Header.Get("Authorization") != "Bearer test" {
			t.Errorf("unexpected %s %s", r.Method, r.URL)
		}
		for k, v := range tc.Request.Headers {
			if r.Header.Get(k) != v {
				t.Errorf("%s got %q want %q", k, r.Header.Get(k), v)
			}
		}
		body, err := io.ReadAll(r.Body)
		if err != nil {
			t.Error(err)
		}
		if tc.Request.JSON != nil {
			var got map[string]any
			if err = json.Unmarshal(body, &got); err != nil {
				t.Error(err)
			}
			var a, b []byte
			a, err = json.Marshal(got)
			if err != nil {
				t.Error(err)
			}
			b, err = json.Marshal(tc.Request.JSON)
			if err != nil {
				t.Error(err)
			}
			if !bytes.Equal(a, b) {
				t.Errorf("Go %s Python %s", a, b)
			}
		} else if fmt.Sprintf("%x", sha256.Sum256(body)) != tc.Request.SHA256 {
			t.Error("PCM mismatch")
		}
		w.WriteHeader(tc.Status)
		if _, err = w.Write(reply); err != nil {
			t.Error(err)
		}
	}))
	defer server.Close()
	source := oauth2.StaticTokenSource(&oauth2.Token{AccessToken: "test"})
	var err error
	if tc.Request.JSON != nil {
		client := newWithTransport(server.URL+endpointPath, source, 5*time.Second, server.Client().Transport)
		defer client.Close()
		err = client.Transcript(t.Context(), tc.UID, "ios", pushd.TranscriptItem{MemoryID: "c", RequestID: "session:1", Segments: []json.RawMessage{
			json.RawMessage(`{"text":"Olá 🎙","speaker_grouping_internal":"hidden","start":0.5}`),
			json.RawMessage(`{"text":"二","words":[{"speaker":"a"}],"end":null}`),
		}})
	} else {
		client := newAudioWithTransport(server.URL+audioEndpointPath, source, 5*time.Second, server.Client().Transport)
		defer client.Close()
		err = client.Audio(t.Context(), tc.UID, pushd.AudioItem{SampleRate: 8000, Data: bytes.Repeat([]byte("xy"), 32000)})
	}
	if (err == nil) != (tc.Status == 202) {
		t.Fatalf("Python HTTP %d, adapter %v", tc.Status, err)
	}
}
