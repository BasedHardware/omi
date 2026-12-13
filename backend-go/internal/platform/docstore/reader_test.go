package docstore_test

import (
	"context"
	"errors"
	"os"
	"slices"
	"strings"
	"testing"
	"time"

	"cloud.google.com/go/firestore"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func openReader(t *testing.T, opts ...docstore.ReaderOption) (*docstore.Reader, *firestore.Client) {
	t.Helper()
	bench := docstoretest.Open(t)
	// The bench keeps its isolated project in the resource path of the raw client.
	project := strings.SplitN(bench.Raw.Collection("users").Path, "/", 3)[1]
	reader, err := docstore.OpenReader(t.Context(), docstore.Config{
		Project: project, Emulator: os.Getenv(docstoretest.HostEnv),
	}, opts...)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := reader.Close(); err != nil {
			t.Error(err)
		}
	})
	return reader, bench.Raw
}

func seedReaderDoc(t *testing.T, raw *firestore.Client, path string, fields map[string]any) time.Time {
	t.Helper()
	written, err := raw.Doc(path).Set(t.Context(), fields)
	if err != nil {
		t.Fatal(err)
	}
	return written.UpdateTime
}

func TestReaderLookupKeepsOrderAndRepresentsMissingDocuments(t *testing.T) {
	t.Parallel()
	reader, raw := openReader(t)
	aTime := seedReaderDoc(t, raw, "items/a", map[string]any{"state": "a"})
	bTime := seedReaderDoc(t, raw, "items/b", map[string]any{"state": "b"})

	a, b := ref(t, "items", "a"), ref(t, "items", "b")
	got, err := reader.Lookup(t.Context(), []docstore.Ref{b, ref(t, "items", "missing"), a, b})
	if err != nil {
		t.Fatal(err)
	}
	if len(got) != 4 {
		t.Fatalf("got %d snapshots, want 4", len(got))
	}
	for _, want := range []struct {
		index int
		state string
		at    time.Time
	}{{0, "b", bTime}, {2, "a", aTime}, {3, "b", bTime}} {
		row := got[want.index]
		if !row.Exists || row.Fields["state"] != want.state || !row.UpdateTime.Equal(want.at) {
			t.Errorf("snapshot %d = %+v, want state %s and timestamp %v", want.index, row, want.state, want.at)
		}
	}
	if got[1].Exists || got[1].Fields != nil || !got[1].UpdateTime.IsZero() {
		t.Errorf("missing document = %+v, want an absent snapshot", got[1])
	}
}

func TestReaderScanChildrenPagesWithinParentAndProjectsFields(t *testing.T) {
	t.Parallel()
	reader, raw := openReader(t)
	const prefix = "users/u/sync_content_ledger/"
	since := time.Date(2026, 12, 1, 0, 0, 0, 0, time.UTC)
	created := since.Add(time.Minute)
	fields := map[string]any{"created_at": created, "extra": "unprojected"}
	bUpdated := seedReaderDoc(t, raw, prefix+"b", fields)
	aUpdated := seedReaderDoc(t, raw, prefix+"a", fields)
	updates := map[string]time.Time{"a": aUpdated, "b": bUpdated}
	seedReaderDoc(t, raw, prefix+"too-old", map[string]any{"created_at": since})
	seedReaderDoc(t, raw, "users/other/sync_content_ledger/c", fields)

	parent := ref(t, "users", "u")
	scan := docstore.GroupScan{
		Collection: "sync_content_ledger",
		Filters:    []docstore.Filter{{Field: "created_at", Operator: ">", Value: since}},
		Orders:     []docstore.ScanOrder{{Field: "created_at"}},
		Fields:     []string{"created_at"},
		Limit:      1,
	}
	partial := scan
	partial.After = []any{created}
	if _, err := reader.ScanChildren(t.Context(), parent, partial); !errors.Is(err, docstore.ErrPath) {
		t.Fatalf("partial cursor = %v, want ErrPath", err)
	}
	for _, id := range []string{"a", "b"} {
		page, err := reader.ScanChildren(t.Context(), parent, scan)
		if err != nil {
			t.Fatal(err)
		}
		if len(page) != 1 || page[0].Path != prefix+id || len(page[0].Fields) != 1 || page[0].Fields["created_at"] != created {
			t.Fatalf("page for %s = %+v", id, page)
		}
		if !page[0].UpdateTime.Equal(updates[id]) {
			t.Fatalf("update time for %s = %v, want %v", id, page[0].UpdateTime, updates[id])
		}
		scan.After = []any{page[0].Fields["created_at"]}
		scan.AfterPath = page[0].Path
	}
	if page, err := reader.ScanChildren(t.Context(), parent, scan); err != nil || len(page) != 0 {
		t.Fatalf("expected end of scan, got %+v, %v", page, err)
	}
}

func TestReaderReadsDuringTransactionWithoutAbortingIt(t *testing.T) {
	t.Parallel()
	reader, raw := openReader(t)
	seedReaderDoc(t, raw, "items/a", map[string]any{"state": "before"})
	doc, lookup := raw.Doc("items/a"), ref(t, "items", "a")

	ctx, cancel := context.WithTimeout(t.Context(), 15*time.Second)
	defer cancel()
	err := raw.RunTransaction(ctx, func(ctx context.Context, tx *firestore.Transaction) error {
		if _, err := tx.Get(doc); err != nil {
			return err
		}
		if err := tx.Set(doc, map[string]any{"state": "after"}); err != nil {
			return err
		}
		got, err := reader.Lookup(ctx, []docstore.Ref{lookup})
		if err != nil {
			return err
		}
		if len(got) != 1 || got[0].Fields["state"] != "before" {
			return errors.New("reader did not see the previously committed state")
		}
		return nil
	}, firestore.MaxAttempts(1))
	if err != nil {
		t.Fatalf("transaction failed alongside the Reader: %v", err)
	}
	got, err := raw.Doc("items/a").Get(t.Context())
	if err != nil || got.Data()["state"] != "after" {
		t.Fatalf("transaction write was not committed: %v", err)
	}
}

func TestReaderRejectsOutOfBoundsReads(t *testing.T) {
	t.Parallel()
	reader, _ := openReader(t)
	for _, refs := range [][]docstore.Ref{nil, make([]docstore.Ref, 101), {{}}} {
		if _, err := reader.Lookup(t.Context(), refs); !errors.Is(err, docstore.ErrPath) {
			t.Errorf("Lookup with %d invalid refs = %v, want ErrPath", len(refs), err)
		}
	}

	scan := docstore.GroupScan{Collection: "items", Fields: []string{"name"}, Limit: 501}
	if _, err := reader.ScanChildren(t.Context(), ref(t, "users", "u"), scan); !errors.Is(err, docstore.ErrPath) {
		t.Errorf("ScanChildren above limit = %v, want ErrPath", err)
	}
}

func TestReaderRejectsScansOutsideAnOwner(t *testing.T) {
	t.Parallel()
	reader, _ := openReader(t)
	scan := docstore.GroupScan{Collection: "items", Fields: []string{"name"}, Limit: 1}
	for _, parent := range []docstore.Ref{{}, ref(t, "items", "not-an-owner")} {
		if _, err := reader.ScanChildren(t.Context(), parent, scan); !errors.Is(err, docstore.ErrPath) {
			t.Errorf("non-owner ScanChildren = %v, want ErrPath", err)
		}
	}
}

func TestReaderCountsSuccessfulEmptyAndFailedReadsOnce(t *testing.T) {
	t.Parallel()
	var calls []string
	reader, raw := openReader(t, docstore.WithReadCounter(func(op string) {
		calls = append(calls, op)
	}))
	const marker = docstore.MarkerCollection + "/owner"
	seedReaderDoc(t, raw, marker, map[string]any{"wipe_status": "pending"})
	fields, err := reader.ReadDeletionMarker(t.Context(), "owner")
	if err != nil || fields["wipe_status"] != "pending" {
		t.Fatalf("existing marker returned %+v, %v", fields, err)
	}
	fields, err = reader.ReadDeletionMarker(t.Context(), "missing")
	if err != nil || fields != nil {
		t.Fatalf("missing marker returned %+v, %v", fields, err)
	}
	scan := docstore.GroupScan{Collection: "items", Fields: []string{"name"}, Limit: 1}
	if rows, err := reader.ScanChildren(t.Context(), ref(t, "users", "u"), scan); err != nil || len(rows) != 0 {
		t.Fatalf("empty child scan returned %+v, %v", rows, err)
	}
	if _, err := reader.ScanChildren(t.Context(), docstore.Ref{}, scan); !errors.Is(err, docstore.ErrPath) {
		t.Fatalf("invalid child scan returned %v", err)
	}
	if _, err := reader.Lookup(t.Context(), nil); !errors.Is(err, docstore.ErrPath) {
		t.Fatalf("invalid lookup returned %v", err)
	}
	if got, err := reader.Lookup(t.Context(), []docstore.Ref{ref(t, "items", "missing")}); err != nil || len(got) != 1 || got[0].Exists {
		t.Fatalf("missing lookup returned %+v, %v", got, err)
	}
	cancelled, cancel := context.WithCancel(t.Context())
	cancel()
	if _, err := reader.ScanChildren(cancelled, ref(t, "users", "u"), scan); err == nil {
		t.Fatal("child scan succeeded on a cancelled context")
	}
	want := []string{"read_deletion_marker", "read_deletion_marker", "scan_children", "scan_children", "lookup", "lookup", "scan_children"}
	if !slices.Equal(calls, want) {
		t.Errorf("read calls = %v, want %v", calls, want)
	}
}

func TestReaderCountMatchesEveryFilterIncludingNestedFieldsAndIn(t *testing.T) {
	t.Parallel()
	var ops []string
	reader, raw := openReader(t, docstore.WithReadCounter(func(op string) { ops = append(ops, op) }))
	for id, trigger := range map[string]string{"a": "audio_bytes", "b": "audio_bytes", "c": "transcript_processed", "d": "audio_bytes"} {
		seedReaderDoc(t, raw, "plugins_data/"+id, map[string]any{
			"id": id, "external_integration": map[string]any{"triggers_on": trigger},
		})
	}
	counter := docstore.NewCounter(reader)
	got, err := counter.Count(t.Context(), "plugins_data",
		docstore.Filter{Field: "id", Operator: "in", Value: []string{"a", "c", "d", "missing"}},
		docstore.Filter{Field: "external_integration.triggers_on", Operator: "==", Value: "audio_bytes"})
	if err != nil || got != 2 {
		t.Fatalf("count: %d, %v", got, err)
	}
	if none, err := counter.Count(t.Context(), "plugins_data", docstore.Filter{Field: "id", Operator: "==", Value: "zz"}); err != nil || none != 0 {
		t.Fatalf("empty count: %d, %v", none, err)
	}
	if _, err := counter.Count(t.Context(), "users/u/x"); !errors.Is(err, docstore.ErrPath) {
		t.Fatalf("nested collection: %v", err)
	}
	if !slices.Equal(ops, []string{"count", "count", "count"}) {
		t.Fatalf("read counter: %q", ops)
	}
}
