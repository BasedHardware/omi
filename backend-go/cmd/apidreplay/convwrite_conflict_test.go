package apidreplay

import (
	"encoding/json"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/cmd/apid/livepoll"
	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

// Race the first commit against the recorded revision. Python starts with that
// revision. Go must reload it, including its access checks, before answering.
func TestConversationEditConflict(t *testing.T) {
	dir := unpackCases(t, "convwrite")
	for _, tc := range []struct {
		name   string
		stages int
	}{
		{"title-heartbeat", 2}, {"starred-heartbeat", 2}, {"visibility-heartbeat", 2}, {"unlink-heartbeat", 2},
		{"starred-paid", 3}, {"starred-deleted", 1}, {"starred-busy", 3},
	} {
		t.Run(tc.name, func(t *testing.T) {
			ctx := t.Context()
			b := docstoretest.Open(t)
			rdb := redistest.Open(t, os.Getenv)
			uid := redistest.Unique(t, "edit-")
			t.Cleanup(func() { deleteOwnerKeys(t, rdb, uid) })
			name := tc.name
			busy := name == "starred-busy"
			if busy {
				name = "starred-heartbeat"
			}
			raw, err := os.ReadFile(filepath.Join(dir, "convwrite-"+name+".json"))
			if err != nil {
				t.Fatal(err)
			}
			var c parityCase
			if err = json.Unmarshal(renameOwner(raw, uid), &c); err != nil {
				t.Fatal(err)
			}
			source := "users/" + uid + "/conversations/note-" + uid
			doc := b.Raw.Doc(source)
			emulator := restEmulator{base: "http://" + os.Getenv(docstoretest.HostEnv), documents: strings.TrimSuffix(doc.Path, "/"+source)}
			emulator.seed(t, c.Given.Firestore)
			before := emulator.dump(t)
			// The earlier read sees an eligible note with a previous heartbeat.
			var previous struct {
				Fields map[string]any `json:"fields"`
			}
			if err = json.Unmarshal(c.Given.Firestore[source], &previous); err != nil {
				t.Fatal(err)
			}
			previous.Fields["deleted"] = map[string]any{"booleanValue": false}
			bump := func(n int) {
				t.Helper()
				previous.Fields["processing_heartbeat_at"] = map[string]any{"timestampValue": time.Unix(int64(100+n), 0).UTC().Format(time.RFC3339)}
				emulator.seed(t, map[string]json.RawMessage{source: json.RawMessage(compact(t, previous))})
			}
			bump(0)
			s := livepoll.New(b.Store, rdb, clock.Fixed{T: c.Given.Clock}, crypt.New("test-encryption-secret-for-e2e-testing-32chars!"), func(string) (string, bool) { return "", false }, nil)
			stage := s.StageEdit
			stages := 0
			s.StageEdit = func(tx *docstore.Tx, owner, id string, fields map[string]any, version time.Time) error {
				stages++
				if busy {
					bump(stages)
				} else if stages == 1 {
					emulator.seed(t, map[string]json.RawMessage{source: c.Given.Firestore[source]})
				}
				return stage(tx, owner, id, fields, version)
			}
			kit := apitest.Open(t, convwrite.Actions(s), apitest.Deps{ActivityHook: apitest.IgnoreActivity, Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
			got := httptest.NewRecorder()
			start := time.Now()
			kit.Handler().ServeHTTP(got, request(t, c))
			in := window{start.Add(-2 * time.Second), time.Now().Add(2 * time.Second)}
			if stages != tc.stages {
				t.Errorf("staged %d times, want %d", stages, tc.stages)
			}
			if busy {
				snap, getErr := doc.Get(ctx)
				if getErr != nil || got.Code < 500 || snap.Data()["starred"] != false {
					t.Errorf("exhausted retry: status %d, read %v", got.Code, getErr)
				}
				return
			}
			if got.Code != c.Then.Status || !same(t, normal(t, in.mask(responseBody(got, c.ID))), normal(t, c.Then.Body)) {
				t.Errorf("status/body mismatch: Go %d %s, Python %d %s", got.Code, got.Body, c.Then.Status, compact(t, c.Then.Body))
			}
			after := changed(t, before, emulator.dump(t))
			diffKeyed(t, "document", actionTokens(t, c.ID, in.mask(after)), actionTokens(t, c.ID, normal(t, c.Then.FirestoreAfter)), nil)
		})
	}
}
