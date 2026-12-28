package graphrefs

import (
	"errors"
	"fmt"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestGroupReadsOneCitationPerRowFirst(t *testing.T) {
	reads := 0
	b := Batch{Many: func(collection string, ids []string) ([]docstore.Snapshot, error) {
		if reads += len(ids); reads > 768 {
			return nil, ErrBudget
		}
		out := make([]docstore.Snapshot, len(ids))
		for i, id := range ids {
			if collection == "memories" {
				out[i] = docstore.Snapshot{Exists: true, Fields: document{"id": id}}
			}
		}
		return out, nil
	}}
	rows := make([]document, 30)
	for i := range rows {
		ids := make([]any, maxCitations)
		for j := range ids {
			ids[j] = fmt.Sprintf("k%02d-%03d", i, j)
		}
		rows[i] = document{"memory_ids": ids}
	}
	if err := b.Prepare(rows); err != nil {
		t.Fatal(err)
	}
	for _, row := range rows {
		if live, err := b.Supported(row); err != nil || !live {
			t.Fatalf("live=%t err=%v", live, err)
		}
	}
	if reads != 3*len(rows) {
		t.Fatalf("reads=%d", reads)
	}
}

func TestGroupBudgetExhaustion(t *testing.T) {
	for _, limit := range []int{6, 303} {
		reads := 0
		b := Batch{Many: func(collection string, ids []string) ([]docstore.Snapshot, error) {
			if reads+len(ids) > limit {
				return nil, ErrBudget
			}
			reads += len(ids)
			out := make([]docstore.Snapshot, len(ids))
			for i, id := range ids {
				if collection == "memories" && id == "m" {
					out[i] = docstore.Snapshot{Exists: true, Fields: document{"id": id}}
				}
			}
			return out, nil
		}}
		ids := make([]any, maxCitations)
		for i := range ids {
			ids[i] = fmt.Sprintf("gone%d", i)
		}
		rows := []document{{"memory_ids": ids}, {"memory_ids": []any{"m"}}}
		if err := b.Prepare(rows); err != nil {
			t.Fatal(err)
		}
		live, err := b.Supported(rows[0])
		if live || (limit == 6 && !errors.Is(err, ErrBudget)) || (limit == 303 && err != nil) {
			t.Fatalf("limit=%d live=%t err=%v", limit, live, err)
		}
		if live, err = b.Supported(rows[1]); !live || err != nil || reads != limit {
			t.Fatalf("limit=%d live=%t err=%v reads=%d", limit, live, err, reads)
		}
	}
}
