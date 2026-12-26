package actionitemstore_test

import (
	"context"
	"encoding/json"
	"fmt"
	"os"
	"slices"
	"strconv"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestCreatedPagesMatchPython(t *testing.T) {
	checkPages(t, "pages", 25000)
	checkPages(t, "budget", 1)
}

func checkPages(t *testing.T, name string, maxDocs int) {
	t.Helper()
	data, err := os.ReadFile("paging/" + name + ".json")
	if err != nil {
		t.Fatal(err)
	}
	var cases []struct {
		Truncated bool     `json:"truncated"`
		Size      int      `json:"size"`
		Offset    int      `json:"offset"`
		IDs       []string `json:"ids"`
		Reads     int64    `json:"reads"`
	}
	if err := json.Unmarshal(data, &cases); err != nil {
		t.Fatal(err)
	}
	for _, tc := range cases {
		t.Run(fmt.Sprintf("%s-%d-%d", name, tc.Size, tc.Offset), func(t *testing.T) {
			var reads atomic.Int64
			docs := docstoretest.OpenAccounted(t, docstore.Accounting{
				Enabled: func(context.Context) bool { return true },
				Read:    func(_, _, _ string, n int) { reads.Add(int64(n)) },
				Write:   func(_, _, _ string) {},
			})
			a := serveBench(t, openWithDocs(t, docs), options{}, maxDocs)
			for i := range tc.Size {
				a.seed(t, fmt.Sprintf("task%04d", i), map[string]any{"created_at": time.Date(2026, 12, 3, 0, 0, 0, 0, time.UTC), "completed": false, "description": "Task"})
			}
			out, err := a.do(t, a.call, "GET /v1/action-items", request{query: map[string]string{"completed": "false", "limit": "2", "offset": strconv.Itoa(tc.Offset), "start_date": "2026-12-02T00:00:00Z"}})
			if err != nil {
				t.Fatal(err)
			}
			body, err := json.Marshal(out.Body)
			if err != nil {
				t.Fatal(err)
			}

			var page struct {
				Truncated bool `json:"truncated"`
				Items     []struct {
					ID string `json:"id"`
				} `json:"action_items"`
			}
			if err := json.Unmarshal(body, &page); err != nil {
				t.Fatal(err)
			}
			if page.Truncated != tc.Truncated {
				t.Errorf("truncated %t, Python %t", page.Truncated, tc.Truncated)
			}
			var ids []string
			for _, row := range page.Items {
				ids = append(ids, row.ID)
			}
			t.Logf("reads Go %d Python %d", reads.Load(), tc.Reads)
			if reads.Load() > tc.Reads {
				t.Errorf("read count exceeds Python %d", tc.Reads)
			}
			if !slices.Equal(ids, tc.IDs) {
				t.Errorf("got %v, Python %v", ids, tc.IDs)
			}
		})
	}
}
