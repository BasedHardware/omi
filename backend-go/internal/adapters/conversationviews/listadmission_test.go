package conversationviews

import (
	"maps"
	"sync"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// stallClock reads base until its stall-th reading, then base+by: a query that took by.
type stallClock struct {
	clock.Fixed
	mu           sync.Mutex
	base         time.Time
	by           time.Duration
	reads, stall int
}

func (c *stallClock) Now() time.Time {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.reads++
	if c.stall > 0 && c.reads >= c.stall {
		return c.base.Add(c.by)
	}
	return c.base
}

// An admission query that outlasts Python's per-query timeout (min of the rest of the 1.5 s
// admission budget and of the page) sets no state, as read_admissions' DeadlineExceeded break
// does (transcribing_hold.py:274-299); one inside it sets the row's admission.
func TestListAdmissionQueryTimeout(t *testing.T) {
	t.Parallel()
	held := map[string]any{
		"status": "completed", "record_lane_owner": "batch_live_v1", "source": "omi", "data_protection_level": "standard",
		"summary_output_present": false, "structured": map[string]any{"title": ""},
		"home_transcription_pending_at": listNow.Add(-time.Hour), "home_transcription_deadline_at": listNow.Add(time.Hour),
		"created_at": listNow.Add(-time.Hour), "started_at": listNow.Add(-time.Hour), "finished_at": listNow.Add(-time.Hour + 7*time.Second),
	}
	for _, tc := range []struct {
		name  string
		took  time.Duration
		state readmodel.Admission
	}{{"inside the timeout", time.Second, "processing"}, {"past the timeout", 2 * time.Second, ""}} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			// Readings in listAdmissions: started, the batch's start, then after its query.
			clk := &stallClock{base: listNow, by: tc.took, stall: 3}
			f := newListFixture(t, clk, nil)
			f.store.batchStage = "dev"
			if _, err := f.bench.Raw.Doc("batch_pipeline_dev_jobs/ready").Set(t.Context(), map[string]any{
				"owner_id": ownerID, "conversation_id": "ready", "state": "ready", "available_at": float64(listNow.Add(-time.Minute).Unix()),
			}); err != nil {
				t.Fatal(err)
			}
			row := readmodel.Row(maps.Clone(held))
			row["id"] = "ready"
			b := readmodel.Budget{MaxDocuments: 25_000, ReadDeadline: listNow.Add(24 * time.Second)}
			var states map[string]readmodel.Admission
			truncated := false
			err := f.store.docs.ReadTenant(t.Context(), apitest.CallForTest(t, ownerID), func(tx docstore.TenantReadTx) error {
				var readErr error
				states, readErr = f.store.listAdmissions(tx, []readmodel.Row{row}, &b, &truncated, listNow)
				return readErr
			})
			if err != nil || states["ready"] != tc.state || truncated {
				t.Fatalf("states %v, truncated %v, %v; want %q", states, truncated, err, tc.state)
			}
			if wantCharged := map[bool]int{true: 1, false: 0}[tc.state != ""]; b.Charged != wantCharged {
				t.Fatalf("charged %d, want %d", b.Charged, wantCharged)
			}
		})
	}
}

// With the cursor lever at 0, Python's legacy list has cursor_enabled false
// (conversations.py:1575): it neither honours a cursor nor mints one, so a still-valid token
// answers the offset-0 page without X-Omi-Next-Cursor.
func TestListCursorLeverOff(t *testing.T) {
	t.Parallel()
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	f.capture("newer", listNow.Add(-time.Minute), nil)
	f.capture("older", listNow.Add(-2*time.Minute), nil)
	first := f.poll("")
	token := first.Header().Get("X-Omi-Next-Cursor")
	if first.Code != 200 || token == "" {
		t.Fatalf("lever on: %d, cursor %q", first.Code, token)
	}
	f.store.list.cfg.CursorEnabled = false
	got := f.poll("statuses=in_progress&limit=1&offset=0&cursor=" + token)
	if got.Code != 200 || got.Body.String() != first.Body.String() || got.Header().Get("X-Omi-Next-Cursor") != "" {
		t.Fatalf("lever off: %d next %q body %.200s; want page one again, no cursor", got.Code, got.Header().Get("X-Omi-Next-Cursor"), got.Body)
	}
}
