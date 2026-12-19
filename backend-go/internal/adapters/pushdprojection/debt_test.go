package pushdprojection

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

type golden struct {
	UID string  `json:"uid"`
	CID string  `json:"cid"`
	ID  *string `json:"id"`
}

func goldens(t *testing.T) []golden {
	t.Helper()
	raw, err := os.ReadFile("testdata/marker_ids.json")
	if err != nil {
		t.Fatal(err)
	}
	var rows []golden
	if err := json.Unmarshal(raw, &rows); err != nil {
		t.Fatal(err)
	}
	return rows
}

func TestMarkerIDMatchesPython(t *testing.T) {
	t.Parallel()
	for _, row := range goldens(t) {
		if row.ID == nil {
			continue
		}
		if got := markerID(row.UID, row.CID); got != *row.ID {
			t.Errorf("markerID(%q, %q) = %s, Python %s", row.UID, row.CID, got, *row.ID)
		}
	}
}

// A zero Debt has no store and no clock: any I/O or clock read would panic.
func TestMarkRefusesOutOfBoundsBeforeIO(t *testing.T) {
	t.Parallel()
	tooMany := make([]string, maxMarkers+1)
	for i := range tooMany {
		tooMany[i] = fmt.Sprint("c", i)
	}
	cases := []struct {
		uid  string
		cids []string
	}{
		{"owner", nil},
		{"owner", []string{}},
		{"owner", tooMany},
		{"own\xffer", []string{"capture"}},
		{"owner", []string{"capture", "cap\xfe"}},
	}
	for _, row := range goldens(t) {
		if row.ID == nil {
			cases = append(cases, struct {
				uid  string
				cids []string
			}{row.UID, []string{"capture", row.CID}})
		}
	}
	for _, c := range cases {
		if _, err := (Debt{}).Mark(t.Context(), c.uid, c.cids); !errors.Is(err, ErrBounds) {
			t.Errorf("Mark(%q, %d cids) = %v, want ErrBounds", c.uid, len(c.cids), err)
		}
	}
}

func markerPath(uid, cid string) string { return collection + "/" + markerID(uid, cid) }

func field[T any](t *testing.T, fields map[string]any, name string) T {
	t.Helper()
	value, ok := fields[name].(T)
	if !ok {
		t.Fatalf("marker field %s = %#v", name, fields[name])
	}
	return value
}

func TestMarkSetsOneMarkerPerDistinctConversation(t *testing.T) {
	bench := docstoretest.Open(t)
	first := time.Date(2026, 12, 15, 6, 0, 0, 123456000, time.UTC)
	cids := make([]string, 0, 300)
	for i := range 300 {
		cids = append(cids, fmt.Sprint("c", i%maxMarkers))
	}
	if _, err := (Debt{Docs: bench.Store, Clock: clock.Fixed{T: first}}).Mark(t.Context(), "owner", cids); err != nil {
		t.Fatal(err)
	}
	docs, err := bench.Raw.Collection(collection).Documents(t.Context()).GetAll()
	if err != nil || len(docs) != maxMarkers {
		t.Fatalf("markers = %d, %v; want %d", len(docs), err, maxMarkers)
	}
	for _, doc := range docs {
		fields := doc.Data()
		cid := field[string](t, fields, "conversation_id")
		if len(fields) != 4 || fields["kind"] != kind || fields["owner_id"] != "owner" ||
			doc.Ref.ID != markerID("owner", cid) || !field[time.Time](t, fields, "requested_at").Equal(first) {
			t.Fatalf("marker %s = %v", doc.Ref.ID, fields)
		}
	}
	before, err := bench.Raw.Doc(markerPath("owner", "c7")).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	later := first.Add(time.Second)
	if _, err = (Debt{Docs: bench.Store, Clock: clock.Fixed{T: later}}).Mark(t.Context(), "owner", []string{"c7"}); err != nil {
		t.Fatal(err)
	}
	after, err := bench.Raw.Doc(markerPath("owner", "c7")).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	if at := field[time.Time](t, after.Data(), "requested_at"); !at.Equal(later) || !after.UpdateTime.After(before.UpdateTime) {
		t.Fatalf("re-mark: requested_at %v, update_time %v -> %v", at, before.UpdateTime, after.UpdateTime)
	}
}

func TestMarkRefusesAnOwnerBeingDeleted(t *testing.T) {
	bench := docstoretest.Open(t)
	bench.Mark(t, "owner", map[string]any{"status": "pending"})
	_, err := (Debt{Docs: bench.Store, Clock: clock.Fixed{T: time.Unix(1, 0)}}).Mark(t.Context(), "owner", []string{"capture"})
	if !errors.Is(err, docstore.ErrOwnerDeleting) || bench.Exists(t, markerPath("owner", "capture")) {
		t.Fatalf("Mark = %v, marker exists %t", err, bench.Exists(t, markerPath("owner", "capture")))
	}
}

// TestPythonAndGoDebt runs Python's real record_projection_rebuild against Go's markers on
// one emulator project. In each direction a rebuild observes version v1, Go's Mark replaces
// the marker, and the rebuild's retire_observed(v1) and retire_stale(v1) must fail and leave
// Go's marker; retire_stale on the version it then observes succeeds.
func TestPythonAndGoDebt(t *testing.T) {
	python := os.Getenv("PUSHDPROJECTION_TEST_PYTHON")
	if python == "" {
		t.Skip("PUSHDPROJECTION_TEST_PYTHON must point to a backend Python 3.11 environment")
	}
	bench := docstoretest.Open(t)
	project := strings.Split(bench.Raw.Doc("a/b").Path, "/")[1]
	const uid = "owner-ü\U0001f600"
	runPython := func(args ...string) string {
		t.Helper()
		cmd := exec.CommandContext(t.Context(), python, append([]string{"testdata/debt_fixture.py", project}, args...)...)
		out, err := cmd.Output()
		if err != nil {
			var stderr []byte
			if exit := (*exec.ExitError)(nil); errors.As(err, &exit) {
				stderr = exit.Stderr
			}
			t.Fatalf("Python %v: %v\n%s%s", args, err, out, stderr)
		}
		return strings.TrimSpace(string(out))
	}
	mark := func(cid string, at time.Time) {
		t.Helper()
		if _, err := (Debt{Docs: bench.Store, Clock: clock.Fixed{T: at}}).Mark(t.Context(), uid, []string{cid}); err != nil {
			t.Fatal(err)
		}
	}
	requestedAt := func(cid string) time.Time {
		t.Helper()
		snap, err := bench.Raw.Doc(markerPath(uid, cid)).Get(t.Context())
		if err != nil {
			t.Fatalf("marker for %q: %v", cid, err)
		}
		return field[time.Time](t, snap.Data(), "requested_at")
	}
	start := time.Date(2026, 12, 15, 6, 0, 0, 0, time.UTC)
	for i, c := range []struct {
		cid      string
		goFirst  bool
		rewrites time.Time
	}{
		{cid: "go-first \"q\"", goFirst: true, rewrites: start.Add(2 * time.Second)},
		{cid: "py-first \\ é", goFirst: false, rewrites: start.Add(3 * time.Second)},
	} {
		// retire_stale's producer check passes only on an empty record_upload_sessions map.
		owner := "users/" + uid + "/conversations/" + c.cid
		if _, err := bench.Raw.Doc(owner).Set(t.Context(), map[string]any{"record_upload_sessions": map[string]any{}}); err != nil {
			t.Fatal(err)
		}
		if c.goFirst {
			mark(c.cid, start.Add(time.Duration(i)*time.Second))
		} else {
			runPython("mark", uid, c.cid)
			if !bench.Exists(t, markerPath(uid, c.cid)) {
				t.Fatalf("Go's marker id does not address Python's marker for %q", c.cid)
			}
		}
		v1 := runPython("observe", uid, c.cid)
		mark(c.cid, c.rewrites)
		runPython("retire_old", uid, c.cid, v1)
		if got := requestedAt(c.cid); !got.Equal(c.rewrites) {
			t.Fatalf("after a stale retire, requested_at = %v, want Go's %v", got, c.rewrites)
		}
		runPython("retire_current", uid, c.cid)
	}
	docs, err := bench.Raw.Collection(collection).Documents(t.Context()).GetAll()
	if err != nil || len(docs) != 0 {
		t.Fatalf("markers left = %d, %v", len(docs), err)
	}
}
