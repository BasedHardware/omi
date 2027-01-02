package apidreplay

import (
	"crypto/rand"
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews"
	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

// The recorded HTTP call supplies the tool arguments and expected structured
// result. Exercise the adapter with that same owner, clock and signing key.
func TestSpeechSearchPython(t *testing.T) {
	t.Parallel()
	host := docstoretest.Host()
	if host == "" {
		if os.Getenv("TEST_FIRESTORE_REQUIRED") == "1" {
			t.Fatal("Firestore emulator required")
		}
		t.Skip("no Firestore emulator")
	}
	files, err := filepath.Glob(filepath.Join(unpackCases(t, "mcp-speech"), "mcp-speech-*.json"))
	if err != nil || len(files) == 0 {
		t.Fatalf("no search cases: %v", err)
	}
	for _, file := range files {
		t.Run(filepath.Base(file), func(t *testing.T) {
			t.Parallel()
			raw, err := os.ReadFile(file)
			if err != nil {
				t.Fatal(err)
			}
			var c parityCase
			if err = json.Unmarshal(raw, &c); err != nil {
				t.Fatal(err)
			}
			var rpc struct {
				Params struct {
					Name      string         `json:"name"`
					Arguments map[string]any `json:"arguments"`
				} `json:"params"`
			}
			if err = json.Unmarshal(c.When.JSON, &rpc); err != nil {
				t.Fatal(err)
			}
			q, err := mcpoauth.ParseRead(mcpoauth.Operation{Name: rpc.Params.Name, Arguments: rpc.Params.Arguments, RPC: true})
			if err != nil {
				t.Fatal(err)
			}
			q.Now = c.Given.Clock
			project := "demo-mcp-" + strings.ToLower(rand.Text()[:10])
			docs, err := docstore.Open(t.Context(), docstore.Config{Project: project, Emulator: host})
			if err != nil {
				t.Fatal(err)
			}
			t.Cleanup(func() {
				if closeErr := docs.Close(); closeErr != nil {
					t.Error(closeErr)
				}
			})
			emulator := restEmulator{base: "http://" + host, documents: "projects/" + project + "/databases/(default)/documents"}
			emulator.seed(t, c.Given.Firestore)
			views := conversationviews.New(docs, crypt.New(corpusKey)).WithMCPSearchCursor(corpusKey, time.Hour)
			read := views.MCPLiteral
			if rpc.Params.Name == "get_conversations" {
				read = views.MCPList
			}
			got, err := read(t.Context(), apitest.CallForTest(t, caseUID), q)
			want := asObject(asObject(c.Then.Body)["result"])["structuredContent"]
			if detail := asObject(asObject(want)["error"]); len(detail) != 0 {
				code, valid := detail["code"].(string)
				if !valid {
					t.Fatalf("missing Python error code: %v", detail)
				}
				status := map[string]int{"unavailable": 503, "not_found": 404}[code]
				if e, ok := errors.AsType[*apix.Error](err); !ok || status == 0 || e.Status != status || e.Detail != detail["message"] || got != nil {
					t.Fatalf("Go %v %v, Python %v", got, err, want)
				}
				return
			}
			if err != nil || want == nil || !same(t, got, want) {
				t.Fatalf("Go %v %v, Python %v", got, err, want)
			}
		})
	}
}
