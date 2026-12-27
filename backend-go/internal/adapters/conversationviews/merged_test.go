package conversationviews

import (
	"encoding/json"
	"net/http"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Exercise the stored job and metadata through row preparation, both detail
// routes and actual masked queries. Lists must never read part evidence.
func TestMergedDetail(t *testing.T) {
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	at := listNow.Add(-time.Hour)
	mid := at.Add(3 * time.Second)
	end := at.Add(7 * time.Second)
	f.capture("rec", at, map[string]any{"recording": true, "claims": []any{map[string]any{
		"conversation_id": "card", "start": mid, "end": end,
	}}})
	fields := map[string]any{
		"status": "completed", "source": "omi", "has_photos": false, "v3_derived": true, "v3_recording_ids": []any{"rec"},
		"transcript_segments": []any{
			map[string]any{"id": "a", "start": 0., "end": 2., "text": "ordinary words", "is_user": true},
			map[string]any{"id": "b", "start": 4., "end": 7., "text": "recorded words", "is_user": true},
		},
	}
	store, reads := meteredStore(t, f.bench)
	f.store.docs = store
	page := func() readTally {
		t.Helper()
		f.capture("card", at, fields)
		*reads = readTally{}
		if res := f.poll("statuses=completed&limit=1&offset=0"); res.Code != http.StatusOK || !strings.Contains(res.Body.String(), `"id":"card"`) {
			t.Fatalf("page: %d %s", res.Code, res.Body)
		}
		return *reads
	}
	before := page()
	fields["merge_target_job_id"] = "job"
	fields["external_data"] = map[string]any{"merge_metadata": map[string]any{
		"source_conversation_ids": []any{"old", "new"},
		"source_details": []any{
			map[string]any{"id": "old", "started_at": at, "finished_at": mid, "speech": "ordinary"},
			map[string]any{"id": "new", "started_at": mid, "finished_at": end, "speech": "v3"},
		},
	}}
	if after := page(); after != before {
		t.Errorf("page reads %+v became %+v", before, after)
	}
	for _, query := range []string{"", poll} {
		*reads = readTally{}
		res := f.detail("card", query)
		body := res.Body.String()
		if res.Code != http.StatusOK || !strings.Contains(body, "ordinary words") || !strings.Contains(body, "recorded words") || *reads != (readTally{5, 3}) {
			t.Errorf("detail %q: %d %s, reads %+v", query, res.Code, body, reads)
		}
	}
	f.mark("old")
	marker, err := f.bench.Raw.Doc("users/" + ownerID + "/deleted_conversations/old").Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	res := f.detail("card", poll)
	var view struct {
		Updated time.Time `json:"updated_at"`
	}
	body := res.Body.String()
	if err := json.Unmarshal(res.Body.Bytes(), &view); err != nil || res.Code != http.StatusOK || strings.Contains(body, "ordinary words") || !strings.Contains(body, "recorded words") || strings.Contains(body, "Synthetic note") || !view.Updated.Equal(marker.UpdateTime.Truncate(time.Microsecond)) {
		t.Fatalf("marked part: %d %s, %v", res.Code, body, err)
	}
	checkPartCounter(t, f)
}

func checkPartCounter(t *testing.T, f listFixture) {
	t.Helper()
	families, err := f.metrics.Gather()
	if err != nil {
		t.Fatal(err)
	}
	for _, family := range families {
		if family.GetName() == "omi_conversation_merge_hidden_speech_total" {
			metrics := family.GetMetric()
			if len(metrics) == 1 && len(metrics[0].GetLabel()) == 1 && label(metrics[0], "reason") == "source_deleted" && metrics[0].GetCounter().GetValue() == 1 {
				return
			}
		}
	}
	t.Error("expected just one withheld part labelled only by reason")
}
