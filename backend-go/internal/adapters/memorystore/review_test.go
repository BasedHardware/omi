package memorystore

import (
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/memories"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func sampleSource(uid string) map[string]any {
	now := time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC)
	return map[string]any{
		"memory_id": "memory", "uid": uid, "visibility": "private", "version": 1,
		"tier": "short_term", "status": "active", "processing_state": "pending",
		"content": "Sample", "source_state": "active", "user_asserted": true,
		"sensitivity_labels": []string{}, "captured_at": now, "updated_at": now,
		"expires_at": now.Add(time.Hour), "promotion": map[string]any{"route": "review"},
		"ledger_commit_id": "c1", "content_hash": "h1",
	}
}

func TestDecodeReviewSource(t *testing.T) {
	for _, tc := range []struct {
		name  string
		edit  func(map[string]any)
		valid bool
	}{
		{"old revision default", func(map[string]any) {}, true},
		{"short term without expiry", func(m map[string]any) { delete(m, "expires_at") }, false},
		{"missing required nullable field", func(m map[string]any) { delete(m, "content") }, false},
		{"bad optional value", func(m map[string]any) { m["superseded_by"] = 5 }, false},
		{"naive datetime", func(m map[string]any) { m["updated_at"] = "2026-01-01T01:00:00" }, false},
		{"active evidence absent", func(m map[string]any) { m["user_asserted"] = false }, false},
		{"old active evidence", func(m map[string]any) {
			m["user_asserted"] = false
			m["evidence"] = []any{map[string]any{
				"evidence_id": "ev", "source_type": "conversation", "source_id": "conv",
				"source_version": "1", "artifact_preservation": "preserved",
			}}
		}, true},
		{"malformed nested evidence", func(m map[string]any) { m["evidence"] = []any{map[string]any{"evidence_id": "ev"}} }, false},
		{"non-fact slot", func(m map[string]any) { m["kind"], m["slot"] = "document", "sample" }, false},
		{"ledger intent missing", func(m map[string]any) { m["ledger_schema_version"] = "knowledge_ledger.v1" }, false},
		{"legacy ledger", func(m map[string]any) {
			m["ledger_schema_version"], m["write_reason"] = "knowledge_ledger.v1", "legacy_migration"
		}, true},
		{"active long term without sequence", func(m map[string]any) { m["tier"], m["processing_state"] = "long_term", "processed" }, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			m := sampleSource("test")
			tc.edit(m)
			got, ok := decodeReviewSource(m)
			if ok != tc.valid || (ok && got.revision != 1) {
				t.Fatalf("valid = %v, revision = %d", ok, got.revision)
			}
		})
	}
}

func TestReviewDetailFence(t *testing.T) {
	bench := docstoretest.Open(t)
	const uid = "uid-review"
	store := New(bench.Store)
	for _, tc := range []struct {
		name   string
		row    map[string]any
		source map[string]any
		reason string
	}{
		{name: "absent row"},
		{name: "old row", row: map[string]any{
			"candidate":  map[string]any{"id": "legacy"},
			"created_at": time.Date(2026, 1, 1, 0, 0, 0, 1000000, time.UTC),
		}},
		{name: "current source", row: canonicalRow(), source: sampleSource(uid)},
		{name: "missing source", row: canonicalRow(), reason: "canonical_review_source_missing"},
		{name: "stale source", row: canonicalRow(), source: sampleSource(uid), reason: "canonical_review_source_stale"},
		{name: "malformed source", row: canonicalRow(), source: map[string]any{"uid": uid}, reason: "canonical_review_source_invalid"},
		{name: "cross tenant source", row: canonicalRow(), source: sampleSource("other"), reason: "canonical_review_source_invalid"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			sourceRef := bench.Raw.Doc("users/" + uid + "/memory_items/memory")
			if _, err := sourceRef.Delete(t.Context()); err != nil {
				t.Fatal(err)
			}
			if tc.source != nil {
				if tc.name == "stale source" {
					tc.source["item_revision"] = 2
				}
				if _, err := sourceRef.Set(t.Context(), tc.source); err != nil {
					t.Fatal(err)
				}
			}
			id := docID(tc.name)
			if tc.row != nil {
				if _, err := bench.Raw.Doc("users/"+uid+"/memory_review_queue/"+id).Set(t.Context(), tc.row); err != nil {
					t.Fatal(err)
				}
			}
			got, err := store.ReviewDetail(t.Context(), apitest.CallForTest(t, uid), id)
			if tc.row == nil {
				if !errors.Is(err, memories.ErrReviewNotFound) || got != nil {
					t.Fatalf("expected absent review, got %v", err)
				}
				return
			}
			reason := fields(got).text("reason")
			if err != nil || got == nil || reason != tc.reason {
				t.Fatalf("present=%v reason=%q err=%v", got != nil, reason, err)
			}
			if tc.name == "old row" && (got["status"] != "pending" || got["review_id"] != id ||
				got["created_at"] != "2026-01-01T00:00:00.001000Z") {
				t.Fatal("legacy review defaults or timestamp encoding differ")
			}
			if reason != "" {
				candidate, ok := got["candidate"].(map[string]any)
				if !ok || len(candidate) != 1 || got["status"] != "tombstoned" {
					t.Fatal("source refusal retained candidate data")
				}
			}
		})
	}
	other, err := store.ReviewDetail(t.Context(), apitest.CallForTest(t, "other"), docID("old row"))
	if !errors.Is(err, memories.ErrReviewNotFound) || other != nil {
		t.Fatalf("foreign queue row accessible: %v", err)
	}
	bench.Mark(t, uid, map[string]any{"wipe_status": "pending_deletion"})
	got, err := store.ReviewDetail(t.Context(), apitest.CallForTest(t, uid), docID("old row"))
	if !errors.Is(err, docstore.ErrOwnerDeleting) || got != nil {
		t.Fatalf("expected fence refusal, got %v", err)
	}
}

func docID(name string) string { return "fixture-" + name }

func canonicalRow() map[string]any {
	return map[string]any{
		"authority": "canonical_memory", "status": "pending_review", "fact_id": "memory",
		"candidate":        map[string]any{"id": "memory", "content": "Sample"},
		"source_commit_id": "c1", "source_item_revision": 1, "source_content_hash": "h1",
		"permitted_uses": []string{"sample"},
	}
}

func TestCanonicalReviewProjection(t *testing.T) {
	bench := docstoretest.Open(t)
	const uid = "uid-projection"
	store := New(bench.Store)
	for _, tc := range []struct {
		name, status               string
		fact                       any
		wantID, wantStatus, reason string
	}{
		{"resolved", "resolved", " memory ", "memory", "resolved", ""},
		{"numeric fact", "pending", int64(42), "42", "tombstoned", "canonical_review_source_missing"},
		{"fallback", "pending_review", int64(0), "17", "tombstoned", "canonical_review_identity_missing"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			row := canonicalRow()
			row["status"], row["fact_id"] = tc.status, tc.fact
			fields(row).object("candidate")["id"] = int64(17)
			ref := bench.Raw.Doc("users/" + uid + "/memory_review_queue/" + tc.name)
			if _, err := ref.Set(t.Context(), row); err != nil {
				t.Fatal(err)
			}
			got, err := store.ReviewDetail(t.Context(), apitest.CallForTest(t, uid), tc.name)
			if err != nil {
				t.Fatal(err)
			}
			candidate := fields(got).object("candidate")
			uses, ok := got["permitted_uses"].([]string)
			if len(candidate) != 1 || candidate["id"] != tc.wantID || !ok || len(uses) != 0 ||
				got["status"] != tc.wantStatus || fields(got).text("reason") != tc.reason {
				t.Fatalf("unexpected projection: %v", got)
			}
			snap, err := ref.Get(t.Context())
			if err != nil || snap.Data()["status"] != tc.status || fields(snap.Data()).object("candidate")["content"] != "Sample" {
				t.Fatal("projection changed stored review")
			}
		})
	}
}
