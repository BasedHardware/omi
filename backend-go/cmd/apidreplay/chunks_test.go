package apidreplay

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"

	"google.golang.org/api/firestore/v1"
	"google.golang.org/api/option"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/adminopstailstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/adminopstail"
	"github.com/BasedHardware/omi/backend-go/internal/api/edge/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestChunkDiagnostics(t *testing.T) {
	replay(t, "testdata/chunk-diagnostics", func(t *testing.T, e env) apix.Unit {
		t.Helper()
		var f struct {
			Given struct {
				Env       map[string]string `json:"env"`
				Rule      map[string]any    `json:"rule"`
				Providers []struct {
					Respond struct {
						JSON json.RawMessage `json:"json"`
					} `json:"respond"`
				} `json:"providers"`
			} `json:"given"`
			Then struct {
				Effects []struct {
					Method string `json:"method"`
					Path   string `json:"path"`
				} `json:"effects"`
			} `json:"then"`
		}
		if err := json.Unmarshal(e.Case, &f); err != nil {
			t.Fatal(err)
		}
		rule, err := rules.RuleFromDoc("mobile-private-chunk-diagnostics", f.Given.Rule)
		if err != nil {
			t.Fatal(err)
		}
		var calls atomic.Int32
		srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			i := int(calls.Add(1)) - 1
			if i >= len(f.Then.Effects) || r.Method != f.Then.Effects[i].Method || r.URL.Path != strings.ReplaceAll(f.Then.Effects[i].Path, "<project>", "demo-chunk") {
				t.Errorf("unexpected TTL request %s %s", r.Method, r.URL.Path)
				w.WriteHeader(http.StatusBadRequest)
				return
			}
			w.Header().Set("Content-Type", "application/json")
			if _, writeErr := w.Write(f.Given.Providers[i].Respond.JSON); writeErr != nil {
				t.Error(writeErr)
			}
		}))
		t.Cleanup(func() {
			srv.Close()
			if int(calls.Load()) != len(f.Then.Effects) {
				t.Error("missing TTL read")
			}
		})
		client, err := firestore.NewService(t.Context(), option.WithoutAuthentication(), option.WithEndpoint(srv.URL+"/"))
		if err != nil {
			t.Fatal(err)
		}
		controls := adminopstailstore.ChunkControls{Fields: client.Projects.Databases.CollectionGroups.Fields, Database: "projects/demo-chunk/databases/(default)",
			Snapshot: func(context.Context, apix.Call) rules.FlagSnapshot {
				return rules.FlagSnapshot{Rules: []rules.FlagRule{rule}}
			}}
		return adminopstail.ChunkDiagnostics(adminopstail.Ports{Store: adminopstailstore.Store{DB: e.Docs}, Clock: e.Clock, Diagnostics: controls, Config: adminopstail.Config{ChunkEnabled: f.Given.Env["MOBILE_CHUNK_DIAGNOSTICS_ENABLED"] == "true"}})
	})
}
