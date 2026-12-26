package searchtoolsstore_test

import (
	"maps"
	"strings"
	"testing"
	"time"

	st "github.com/BasedHardware/omi/backend-go/internal/api/searchtools"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

// Either mark keeps a conversation out of every tile, and one that is also deleted or a
// recording is subtracted once.
func TestOverviewLeavesEarlyRecordingsOut(t *testing.T) {
	b := open(t, nil)
	const base = "users/" + owner + "/"
	b.put(t, base+"folders/f", st.Object{"name": "Work", "order": 1})
	for id, extra := range map[string]st.Object{
		"later":     {},
		"second":    {"pre_pairing_quarantined": false},
		"early":     {"pre_pairing_quarantined": true},
		"reason":    {"home_hidden_reason": "pre_account_untrusted_capture"},
		"both":      {"pre_pairing_quarantined": true, "home_hidden_reason": "pre_account_untrusted_capture"},
		"deleted":   {"pre_pairing_quarantined": true, "deleted": true, "geolocation": nil},
		"recording": {"pre_pairing_quarantined": true, "recording": true},
	} {
		row := st.Object{"starred": true, "discarded": false, "folder_id": "f", "geolocation": st.Object{"latitude": 1.25}}
		maps.Copy(row, extra)
		b.put(t, base+"conversations/"+id, row)
	}
	body := b.request(t, "GET", "/v1/search/overview", "", apitest.Bearer(owner), 200, `"starred":2`).Body.String()
	for _, want := range []string{`"count":2`, `"places":2`} {
		if !strings.Contains(body, want) {
			t.Error(want, body)
		}
	}
}

func TestNoTaskOnAnEarlyRecording(t *testing.T) {
	b := open(t, nil)
	b.put(t, "users/"+owner+"/conversations/early", st.Object{"pre_pairing_quarantined": true})
	b.put(t, "users/"+owner+"/conversations/later", st.Object{"pre_pairing_quarantined": false})
	auth := apitest.Bearer(owner)
	b.request(t, "POST", "/v1/tools/action-items", `{"description":"x","conversation_id":"early"}`, auth, 200, "not found")
	b.request(t, "POST", "/v1/tools/action-items", `{"description":"x","conversation_id":"later"}`, auth, 200, "Added: x")
}

// No tool names or changes a task with the mark, nor the tasks of a recording with it.
func TestTasksOfAnEarlyRecordingAreNotListed(t *testing.T) {
	b := open(t, nil)
	const base = "users/" + owner + "/"
	auth := apitest.Bearer(owner)
	const list = "/v1/tools/action-items"
	for id, mark := range map[string]st.Object{
		"flag": {"pre_pairing_quarantined": true}, "reason": {"home_hidden_reason": "pre_account_untrusted_capture"},
	} {
		b.put(t, base+"conversations/"+id, mark)
		b.put(t, base+"action_items/of-"+id, st.Object{"description": "harbor", "completed": false, "conversation_id": id, "created_at": time.Now()})
		unknown := b.request(t, "GET", list+"?conversation_id=unknown", "", auth, 200, "").Body.String()
		if got := b.request(t, "GET", list+"?conversation_id="+id, "", auth, 200, "").Body.String(); got != unknown {
			t.Errorf("%s: %s", id, got)
		}
		own := maps.Clone(mark)
		maps.Copy(own, st.Object{"description": "lantern", "completed": false, "created_at": time.Now()})
		b.put(t, base+"action_items/own-"+id, own)
		b.request(t, "PATCH", list+"/own-"+id, `{"completed":true}`, auth, 200, "not found")
	}
	if body := b.request(t, "GET", list, "", auth, 200, "harbor").Body.String(); strings.Contains(body, "lantern") {
		t.Error(body)
	}
}
