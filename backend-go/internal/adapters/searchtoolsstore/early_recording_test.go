package searchtoolsstore_test

import (
	"maps"
	"strings"
	"testing"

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
