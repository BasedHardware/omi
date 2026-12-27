package reviewstore

import (
	"errors"
	"slices"
	"strconv"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// oneFailing answers every read but the one of this collection that names the document.
type oneFailing struct{ collection, id string }

func (f oneFailing) GetMasked(collection string, ids, _ []string) ([]docstore.Snapshot, error) {
	if collection == f.collection && slices.Contains(ids, f.id) {
		return nil, errors.New("unavailable")
	}
	rows := make([]docstore.Snapshot, len(ids))
	for i := range ids {
		rows[i].Fields = map[string]any{"sync_merged_into": "second", "deleted_spans": []any{map[string]any{"conversation_id": "gone"}}}
	}
	return rows, nil
}

// One failed read must not look like "nothing was deleted beside it", whichever of the reads it is.
func TestDeletedBesideNeedsEveryRead(t *testing.T) {
	changes := []map[string]any{{"edits": []any{map[string]any{"collection": conversationRows, "document_id": "kept"}}}}
	living := map[string]map[string]any{"kept": {"v3_recording_ids": []any{"first"}}}
	if found, err := deletedBeside(oneFailing{}, changes, living); err != nil || !found["kept"].every {
		t.Fatalf("without a failure: %v, %v", found, err)
	}
	for _, failing := range []oneFailing{{conversationRows, "first"}, {conversationRows, "second"}, {"deleted_conversations", "gone"}} {
		if found, err := deletedBeside(failing, changes, living); !errors.Is(err, docstore.ErrDeletionsUnread) || found != nil {
			t.Errorf("%v: %v, %v; want the refusal", failing, found, err)
		}
	}
}

// manyClaims is a recording that this many other conversations claim, and none of them is deleted.
type manyClaims int

func (n manyClaims) GetMasked(collection string, ids, _ []string) ([]docstore.Snapshot, error) {
	rows := make([]docstore.Snapshot, len(ids))
	if collection == conversationRows {
		claims := make([]any, n)
		for i := range claims {
			claims[i] = map[string]any{"conversation_id": strconv.Itoa(i)}
		}
		rows[0].Fields = map[string]any{"claims": claims}
	}
	return rows, nil
}

func TestDeletedBesideReadsALimitedNumber(t *testing.T) {
	changes := []map[string]any{{"edits": []any{map[string]any{"collection": conversationRows, "document_id": "kept"}}}}
	living := map[string]map[string]any{"kept": {"v3_recording_ids": []any{"first"}}}
	if found, err := deletedBeside(manyClaims(maxBeside), changes, living); err != nil || found["kept"].every {
		t.Errorf("at the limit: %v, %v", found, err)
	}
	if found, err := deletedBeside(manyClaims(maxBeside+1), changes, living); !errors.Is(err, docstore.ErrDeletionsUnread) || found != nil {
		t.Errorf("past it: %v, %v; want the refusal", found, err)
	}
	living["kept"]["v3_recording_ids"] = slices.Repeat([]any{"first"}, maxBeside+1)
	if _, err := deletedBeside(manyClaims(0), changes, living); err != nil {
		t.Errorf("one recording named often: %v", err)
	}
}

func TestAChangeWithoutATimeCountsAsAnOldOne(t *testing.T) {
	deleted := time.Date(2026, 12, 1, 0, 0, 0, 0, time.UTC)
	for name, tc := range map[string]struct {
		q       quoted
		created any
		want    bool
	}{
		"until the deletion":      {quoted{until: deleted}, deleted, true},
		"after it":                {quoted{until: deleted}, deleted.Add(1), false},
		"no readable time":        {quoted{until: deleted}, "2026-12-02", true},
		"nothing was deleted":     {quoted{}, "2026-12-02", false},
		"whenever it was written": {quoted{every: true}, deleted.Add(1), true},
	} {
		if got := tc.q.hides(tc.created); got != tc.want {
			t.Errorf("%s: hides = %v", name, got)
		}
	}
}
