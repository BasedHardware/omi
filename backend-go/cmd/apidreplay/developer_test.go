package apidreplay

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"maps"
	"strings"
	"testing"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/devapistore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/devtailstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/mcpkeys"
	"github.com/BasedHardware/omi/backend-go/internal/api/developer"
	"github.com/BasedHardware/omi/backend-go/internal/api/devtail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestDeveloperKeys(t *testing.T) {
	allow := func(context.Context, apix.Call, apix.Input) (map[string]string, *apix.Error) { return nil, nil }
	replay(t, "testdata/developer-keys", func(t *testing.T, e env) apix.Unit {
		t.Helper()
		return developer.Inventory(devapistore.New(e.Docs, e.Clock, 0), developer.Fences{Cutover: allow, Directory: allow})
	}, fixtureFirebase)
}

func TestDeveloperKeyChanges(t *testing.T) {
	replay(t, "testdata/developer-write", func(t *testing.T, e env) apix.Unit {
		t.Helper()
		store := &devtailstore.Store{Docs: e.Docs, Redis: e.Redis, Clock: e.Clock, MCPApp: mcpkeys.GrantApp, Generate: func() (string, string) {
			return developerUUID(), strings.Repeat("ab", 16)
		}}
		return devtail.Unit(store, func(context.Context, apix.Call, apix.Input) *apix.Error { return nil })
	}, fixtureFirebase)
}

func fixtureFirebase(d *apitest.Deps) {
	d.Auth = make(apix.Authenticators)
	d.Auth[apix.AuthFirebaseUser] = devapistore.FirebaseBearer(func(_ context.Context, token string) (string, error) {
		if uid, ok := strings.CutPrefix(token, "fixture-"); ok {
			return uid, nil
		}
		return "", errors.New("invalid test token")
	})
}

func developerUUID() string {
	// The hermetic app consumes the first three UUIDs from seed 7.
	sum := sha256.Sum256([]byte("parity-id:7:4"))
	id := uuid.UUID(sum[:16])
	id[6] = id[6]&15 | 64
	id[8] = id[8]&63 | 128
	return id.String()
}

// Preserve integral floats, top-level nulls and empty objects across the wire. Like the
// replay, expect_go (an approved omission) replaces then.
func compareDeveloperJSON(t *testing.T, in window, path string, raw, got []byte) {
	t.Helper()
	type outcome struct {
		Body any `json:"body"`
	}
	var want struct {
		Then     outcome  `json:"then"`
		ExpectGo *outcome `json:"expect_go"`
	}
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.UseNumber()
	if err := decoder.Decode(&want); err != nil {
		t.Fatal(err)
	}
	if want.ExpectGo != nil {
		want.Then = *want.ExpectGo
	}
	want.Then.Body = withoutRecapOmissions(t, path, want.Then.Body)
	var body any
	response := json.NewDecoder(bytes.NewReader(got))
	response.UseNumber()
	if err := response.Decode(&body); err != nil {
		t.Fatal(err)
	}
	if !same(t, in.mask(body), want.Then.Body) {
		t.Errorf("JSON types differ\nGo %s\nPython %s", compact(t, body), compact(t, want.Then.Body))
	}
}

// recapOmissions are the stored recap fields Go leaves out by design (docs/ports/developer/
// DESIGN.md, Approved differences). The replay reports each as a known difference, not a
// failure, and compares the rest. No other field is excused.
var recapOmissions = []string{"carry_conversation_ids", "hidden", "notification_delivery_completed"}

func withoutRecapOmissions(t *testing.T, path string, body any) any {
	t.Helper()
	top, ok := body.(map[string]any)
	if !ok || !strings.HasPrefix(path, "/v1/dev/user/daily-summaries") {
		return body
	}
	strip := func(value any) any {
		row, ok := value.(map[string]any)
		if !ok {
			return value
		}
		row = maps.Clone(row)
		for _, field := range recapOmissions {
			if _, ok := row[field]; ok {
				t.Logf("known difference: Go leaves out recap field %s", field)
				delete(row, field)
			}
		}
		return row
	}
	if rows, ok := top["summaries"].([]any); ok && len(top) == 1 {
		out := make([]any, len(rows))
		for i, row := range rows {
			out[i] = strip(row)
		}
		return map[string]any{"summaries": out}
	}
	return strip(top)
}

// The recorder and replay seed and inspect through separate clients.
type firestoreCost struct {
	Reads   int `json:"firestore_reads"`
	Writes  int `json:"firestore_writes"`
	Deletes int `json:"firestore_deletes"`
}

func (c *firestoreCost) developerProbe(t *testing.T, id string) []docstore.Accounting {
	t.Helper()
	if !strings.HasPrefix(id, "developer-") {
		return nil
	}
	// Let docstore pass the emulator address. The SDK environment shortcut discards its interceptors.
	t.Setenv("FIRESTORE_EMULATOR_HOST", "")
	return []docstore.Accounting{{
		Enabled: func(context.Context) bool { return true },
		Read: func(_, kind, _ string, n int) {
			if kind != "count" {
				c.Reads += n
			}
		},
		Write: func(_, op, _ string) {
			if op == "delete" {
				c.Deletes++
			} else {
				c.Writes++
			}
		},
	}}
}

func (c *firestoreCost) compare(t *testing.T, want firestoreCost) {
	t.Helper()
	t.Logf("Firestore reads/writes/deletes Go %d/%d/%d Python %d/%d/%d", c.Reads, c.Writes, c.Deletes, want.Reads, want.Writes, want.Deletes)
	if c.Writes != want.Writes || c.Deletes != want.Deletes {
		t.Error("different Firestore mutation count")
	}
}
