package devapistore

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"maps"
	"os"
	"slices"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// vector is one case recorded from Python by testdata/devkey_auth_vectors.py.
type vector struct {
	Name          string `json:"name"`
	Secret        string `json:"secret"`
	Authorization string `json:"authorization"`
	UID           string `json:"uid"`
	Given         struct {
		KeyDoc   map[string]any `json:"key_doc"`
		KeyID    string         `json:"key_id"`
		Deletion *string        `json:"deletion"`
		Fault    string         `json:"fault"`
		Redis    struct {
			Marker *string `json:"marker"`
			Entry  *string `json:"entry"`
		} `json:"redis"`
	} `json:"given"`
	Then struct {
		Status        int             `json:"status"`
		ContentType   string          `json:"content_type"`
		Body          json.RawMessage `json:"body"`
		EntryAfter    *string         `json:"entry_after"`
		FieldsWritten []string        `json:"fields_written"`
	} `json:"then"`
}

// unstamped lists the cases where Python stamps last_used_at and Go, by design, does not:
// it writes nothing for an owner whose deletion fence blocks or cannot be read. Neither is
// visible to a client (design §1 D2 and D7, goal owner 2026-12-15T04:32Z).
var unstamped = map[string]string{
	"deleting-owner-miss":   "D2: no write for an owner being deleted",
	"uid-not-a-document-id": "D7: no write for an owner no fence can guard",
}

// failClosed lists the two replay vectors where Go answers 503 for a key whose revocation
// status is indeterminate after one reload, where the recorded Python answer is 200. The
// difference is by design (SCA-9223); the test fails if the recorded Python answer changes.
// Go writes no stamp for them.
var failClosed = map[string]bool{"marker-empty-unreadable": true, "redis-down": true}

// Replays Python's recorded answers against Go: status, content type, body, the positive
// cache entry left behind and whether the key was stamped. Go writes only last_used_at, so
// Python's id, app_id and scopes rewrites are not compared (design §3).
func TestPythonDeveloperKeyVectors(t *testing.T) {
	t.Parallel()
	raw, err := os.ReadFile("testdata/devkey_auth_vectors.json")
	if err != nil {
		t.Fatal(err)
	}
	var file struct {
		PythonCommit string   `json:"python_commit"`
		Cases        []vector `json:"cases"`
	}
	if err := json.Unmarshal(raw, &file); err != nil {
		t.Fatal(err)
	}
	var passed, closed atomic.Int32
	t.Cleanup(func() {
		t.Logf("Python %s: %d/%d developer-key vectors match, %d answered 503 by design (fail closed)",
			file.PythonCommit, passed.Load(), len(file.Cases), closed.Load())
	})
	for _, v := range file.Cases {
		t.Run(v.Name, func(t *testing.T) {
			t.Parallel()
			if failClosed[v.Name] {
				if v.Then.Status != 200 {
					t.Fatalf("Python no longer admits %s: %d", v.Name, v.Then.Status)
				}
				v.Then.Status, v.Then.ContentType = 503, "application/json"
				v.Then.Body = json.RawMessage(`{"detail":"Authentication temporarily unavailable"}`)
				v.Then.FieldsWritten = nil
				replay(t, v)
				closed.Add(1)
				return
			}
			replay(t, v)
			passed.Add(1)
		})
	}
}

func replay(t *testing.T, v vector) {
	t.Helper()
	b := openAuthSecret(t, v.Secret)
	ctx := t.Context()
	if v.Given.KeyDoc != nil {
		fields := map[string]any{"hashed_key": b.hash}
		maps.Copy(fields, v.Given.KeyDoc)
		if _, err := b.store.Raw.Doc(devCollection+"/"+v.Given.KeyID).Set(ctx, fields); err != nil {
			t.Fatal(err)
		}
	}
	if v.Given.Deletion != nil {
		if _, err := b.store.Raw.Doc(docstore.MarkerCollection+"/"+v.UID).Set(ctx, map[string]any{"wipe_status": *v.Given.Deletion}); err != nil {
			t.Fatal(err)
		}
	}
	if v.Given.Redis.Marker != nil {
		do(t, b.probe.Client, "SET", markerKey(b.hash), *v.Given.Redis.Marker)
	}
	if v.Given.Redis.Entry != nil {
		do(t, b.probe.Client, "SET", contextKey(b.hash), *v.Given.Redis.Entry)
	}
	outage := errors.New("rpc error: code = Unavailable desc = emulated outage")
	switch v.Given.Fault {
	case "":
	case "redis_down":
		b.probe.fault = func([]string) bool { return true }
	case "redis_fill":
		b.probe.fault = func(args []string) bool { return args[0] == "EVAL" }
	case "firestore_lookup":
		b.auth.scan = func(context.Context, string) ([]docstore.ScanRow, error) { return nil, outage }
	case "firestore_stamp":
		b.auth.touch = func(context.Context, string, string, time.Time) error { return outage }
	default:
		t.Fatalf("unknown fault %q", v.Given.Fault)
	}
	authorization := v.Authorization
	if authorization == "" {
		authorization = "Bearer " + b.token
	}
	got := b.serveWith(t, authorization)

	if got.Code != v.Then.Status || got.Header().Get("Content-Type") != v.Then.ContentType {
		t.Fatalf("got %d %q %s; Python %d %q %s", got.Code, got.Header().Get("Content-Type"), got.Body,
			v.Then.Status, v.Then.ContentType, v.Then.Body)
	}
	want := []byte(v.Then.Body)
	if !json.Valid(got.Body.Bytes()) {
		var text string
		if err := json.Unmarshal(want, &text); err != nil || text != got.Body.String() {
			t.Fatalf("body %q; Python %s", got.Body, want)
		}
	} else if !sameJSON(got.Body.Bytes(), want) {
		t.Fatalf("body %s; Python %s", got.Body, want)
	}

	entry := do(t, b.probe.Client, "GET", contextKey(b.hash))
	switch {
	case entry.Nil != (v.Then.EntryAfter == nil):
		t.Fatalf("positive entry after: Go %q (nil %v); Python %v", entry.Str, entry.Nil, v.Then.EntryAfter)
	case v.Then.EntryAfter != nil && entry.Str != *v.Then.EntryAfter && !sameJSON([]byte(entry.Str), []byte(*v.Then.EntryAfter)):
		t.Fatalf("positive entry after: Go %s; Python %s", entry.Str, *v.Then.EntryAfter)
	}

	stamped := false
	if v.Given.KeyDoc != nil {
		snap, err := b.store.Raw.Doc(devCollection + "/" + v.Given.KeyID).Get(ctx)
		if err != nil {
			t.Fatal(err)
		}
		_, stamped = snap.Data()["last_used_at"]
	}
	pythonStamped := slices.Contains(v.Then.FieldsWritten, "last_used_at")
	if reason, ok := unstamped[v.Name]; ok {
		if !pythonStamped || stamped {
			t.Fatalf("expected Python to stamp and Go not to (%s): Python %v, Go %v", reason, pythonStamped, stamped)
		}
		return
	}
	// The pinned Python recording predates the fill gate. A cold lookup
	// must leave a new positive entry before either runtime may stamp.
	filled := v.Then.EntryAfter != nil && (v.Given.Redis.Entry == nil || *v.Given.Redis.Entry != *v.Then.EntryAfter)
	if stamped != (pythonStamped && filled) {
		t.Fatalf("stamped: Go %v; Python wrote %v, cache filled %v", stamped, v.Then.FieldsWritten, filled)
	}
}

// sameJSON compares two JSON documents by value, ignoring key order and spacing.
func sameJSON(a, b []byte) bool {
	var x, y any
	if json.Unmarshal(a, &x) != nil || json.Unmarshal(b, &y) != nil {
		return false
	}
	ax, errX := json.Marshal(x)
	by, errY := json.Marshal(y)
	return errX == nil && errY == nil && bytes.Equal(ax, by)
}
