package conversationviews

import (
	"bytes"
	"encoding/json"
	"errors"
	"maps"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/api/folders"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func enhancedRow(keys []any, tail []byte) map[string]any {
	return map[string]any{
		"data_protection_level": "enhanced", "transcript_segments_compressed": true,
		"folder_id": "folder", "discarded": false, "starred": true, "language": "en",
		"structured": map[string]any{"title": "Synthetic", "overview": "Overview", "category": "personal"},
		"transcript_segments": map[string]any{"format": multipartFormat, "conversation_id": "row",
			"body_codec": "owner_encrypted_binary_v2", "parts": keys, "tail": tail},
	}
}

// Use the inline projection as the oracle even when the equivalent document
// would exceed Firestore's limit. No writer or promotion flag is needed.
func TestEnhancedPartsParity(t *testing.T) {
	for _, tc := range []struct {
		name  string
		sizes []int
	}{
		{"small", []int{8}}, {"below", []int{maxEncodedPart - 1}}, {"at", []int{maxEncodedPart}},
		{"atomic", []int{maxEncodedPart + 1}}, {"aboveMiB", []int{600 << 10, 500 << 10}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			f := newListFixture(t, clock.Fixed{T: listNow}, nil)
			call := apitest.CallForTest(t, ownerID)
			var keys, inline []any
			for i, size := range tc.sizes {
				turn := map[string]any{"id": string(rune('a' + i)), "text": "", "speaker": "SPEAKER_03", "person_id": "fixture", "start": i, "end": i + 1}
				encode := func() []byte {
					raw, err := json.Marshal([]any{turn})
					if err != nil {
						t.Fatal(err)
					}
					return sealTestPart(t, string(raw))
				}
				// Measure overhead within the target zlib block, then pad to the exact sealed size.
				length := size
				if size >= maxEncodedPart-1 {
					length -= 256
				}
				turn["text"] = strings.Repeat("x", length)
				blob := encode()
				if size >= maxEncodedPart-1 {
					turn["text"] = strings.Repeat("x", length+size-len(blob))
					blob = encode()
					if len(blob) != size {
						t.Fatalf("fixture size %d, want %d", len(blob), size)
					}
				}
				keys = append(keys, f.partKey(blob))
				turn["is_user"] = false
				inline = append(inline, turn)
			}
			tail := map[string]any{"id": "tail", "text": "✓", "start": 3, "end": 4, "is_user": true, "speaker_id": 2}
			raw, err := json.Marshal([]any{tail})
			if err != nil {
				t.Fatal(err)
			}
			inline = append(inline, tail)
			fields := enhancedRow(keys, sealTestPart(t, string(raw)))
			seedDetail(t, f.bench, "row", fields)
			got, err := f.store.ReadDetail(t.Context(), call, "row", true)
			if err != nil {
				t.Fatal(err)
			}
			err = f.bench.Store.ReadTenant(t.Context(), call, func(tx docstore.TenantReadTx) error {
				rows, scanErr := tx.ScanChildren(nil, pageScan(conversationScan(1, 0)))
				if scanErr != nil {
					return scanErr
				}
				candidate := rows[0]
				_, cancel, budget := f.store.viewContext(t.Context())
				defer cancel()
				opts := pageOptions{archive: true, budget: budget}
				page, listErr := f.store.listCandidate(tx, ownerID, candidate, opts)
				if listErr != nil {
					return listErr
				}
				candidate.Fields["transcript_segments"] = inline
				wantPage, listErr := f.store.listCandidate(tx, ownerID, candidate, opts)
				if listErr != nil {
					return listErr
				}
				if !sameProjection(t, page, wantPage) {
					t.Fatal("enhanced list differs from inline")
				}
				// Legacy owner detail accepts standard inline only. Keep enhanced wire metadata.
				candidate.Fields["data_protection_level"] = "standard"
				candidate.Fields["transcript_segments_compressed"] = false
				row, projectErr := storedProjection(candidate.Fields)
				if projectErr != nil {
					return projectErr
				}
				want, decodeErr := f.store.decodeOwnerDetail(ownerID, row, candidate.UpdateTime, true)
				if decodeErr != nil {
					return decodeErr
				}
				want.Protection, want.Compressed = "enhanced", true
				row.ownerFields(&want, row.wait)
				if !sameProjection(t, got, want) {
					t.Fatal("enhanced owner detail differs from inline")
				}
				return nil
			})
			if err != nil {
				t.Fatal(err)
			}
			views, err := f.store.InFolder(t.Context(), call, "folder", folders.Page{Limit: 1})
			if err != nil || len(views) != 1 {
				t.Fatalf("folder mismatch: %v", err)
			}
			body, ok := views[0].Body.(map[string]any)
			if !ok || !sameProjection(t, body["transcript_segments"], got.Segments) {
				t.Fatal("folder transcript differs")
			}
		})
	}
}

func TestEnhancedPartsFailClosed(t *testing.T) {
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	key := f.partKey(sealTestPart(t, `[{"text":"fixture","start":0,"end":1}]`))
	fields := enhancedRow([]any{key}, sealTestPart(t, "[]"))
	manifest, ok := fields["transcript_segments"].(map[string]any)
	if !ok {
		t.Fatal("missing manifest")
	}
	for name, change := range map[string]map[string]any{
		"missing second": {"parts": []any{key, strings.Repeat("0", 64)}},
		"duplicate":      {"parts": []any{key, key}},
		"foreign":        {"conversation_id": "other"},
		"bad tail":       {"tail": multipartBlob(t, "fixture")},
		"plaintext":      {"body_codec": nil, "parts": []any{f.partKey(multipartBlob(t, "plain"))}, "tail": multipartBlob(t, "tail")},
		"size":           {"decoded_sizes": []any{int64(1), int64(2)}},
	} {
		t.Run(name, func(t *testing.T) {
			m := maps.Clone(manifest)
			maps.Copy(m, change)
			row := maps.Clone(fields)
			row["transcript_segments"] = m
			seedDetail(t, f.bench, "row", row)
			assertEnhancedFailure(t, f, crypt.ErrUnreadable)
		})
	}
	seedDetail(t, f.bench, "row", fields)
	ref := f.bench.Raw.Doc("users/" + ownerID + "/conversations/row/transcript_parts/" + key)
	if _, err := ref.Set(t.Context(), map[string]any{"blob": sealTestPart(t, "[]")}); err != nil {
		t.Fatal(err)
	}
	assertEnhancedFailure(t, f, crypt.ErrUnreadable)
	fields["is_locked"] = true
	seedDetail(t, f.bench, "row", fields)
	assertEnhancedFailure(t, f, ErrLocked)
	if _, err := f.bench.Raw.Doc("users/"+ownerID+"/deleted_conversations/row").Set(t.Context(), map[string]any{"deleted": true}); err != nil {
		t.Fatal(err)
	}
	assertEnhancedFailure(t, f, ErrMissing)
}

func assertEnhancedFailure(t *testing.T, f listFixture, want error) {
	t.Helper()
	got, err := f.store.ReadDetail(t.Context(), apitest.CallForTest(t, ownerID), "row", true)
	if !errors.Is(err, want) || !sameProjection(t, got, conversations.Detail{}) {
		t.Fatalf("expected empty result and %v, got error %v", want, err)
	}
}

func sameProjection(t *testing.T, a, b any) bool {
	t.Helper()
	left, err := json.Marshal(a)
	if err != nil {
		t.Fatal(err)
	}
	right, err := json.Marshal(b)
	if err != nil {
		t.Fatal(err)
	}
	return bytes.Equal(left, right)
}
