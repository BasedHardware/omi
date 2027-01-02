package screenframestore

import (
	"net/http"
	"strings"
	"testing"
)

// The screenshots of a recording with the pre-pairing mark open for nobody.
func TestScreenshotsOfAnEarlyRecordingStayClosed(t *testing.T) {
	t.Parallel()
	r := makeRig(t)
	now := r.store.Clock.Now()
	r.seed(t, "users/"+testOwner, map[string]any{"meeting_note_screenshots_enabled": true})
	for id, marked := range map[string]bool{"early": true, "later": false} {
		conv := "users/" + testOwner + "/conversations/" + id
		r.seed(t, conv, map[string]any{
			"id": id, "owner_uid": testOwner, "visibility": "shared", "started_at": now, "finished_at": now, "pre_pairing_quarantined": marked,
		})
		r.seed(t, conv+"/screen_frames/f", map[string]any{"id": "f", "role": "banner", "captured_at": now, "storage_bucket": testBucket})
	}
	const early = "/v1/conversations/early/"
	r.want(t, http.MethodGet, early+"screenshots", testOwner, "", http.StatusNotFound)
	r.want(t, http.MethodDelete, early+"screenshots", testOwner, "", http.StatusNotFound)
	r.want(t, http.MethodDelete, early+"screenshots/f", testOwner, "", http.StatusNotFound)
	r.want(t, http.MethodGet, early+"photos/f/image", testOwner, "", http.StatusNotFound)
	r.want(t, http.MethodPatch, early+"screenshot-sharing", testOwner, `{"enabled":true}`, http.StatusNotFound)
	for id, shown := range map[string]bool{"early": false, "later": true} {
		// The public route never says whether a recording exists: it answers with no picture.
		out := string(r.want(t, http.MethodGet, "/v1/conversations/"+id+"/shared/screenshots", "", "", http.StatusOK))
		if strings.Contains(out, "https://screenshots.invalid/") != shown || strings.Contains(out, `"banner":null`) == shown {
			t.Errorf("%s: %s", id, out)
		}
	}
}

// The public route answers a withdrawn recording with no picture.
func TestScreenshotsOfAWithdrawnRecordingAreNotShared(t *testing.T) {
	t.Parallel()
	r := makeRig(t)
	now := r.store.Clock.Now()
	r.seed(t, "users/"+testOwner, map[string]any{"meeting_note_screenshots_enabled": true})
	for id, value := range map[string]any{"flag": true, "stamp": now, "unset": false} {
		conv := "users/" + testOwner + "/conversations/" + id
		r.seed(t, conv, map[string]any{
			"id": id, "owner_uid": testOwner, "visibility": "shared", "started_at": now, "finished_at": now, "v3_owner_deleted": value,
		})
		r.seed(t, conv+"/screen_frames/f", map[string]any{"id": "f", "role": "banner", "captured_at": now, "storage_bucket": testBucket})
		out := string(r.want(t, http.MethodGet, "/v1/conversations/"+id+"/shared/screenshots", "", "", http.StatusOK))
		if strings.Contains(out, "https://screenshots.invalid/") != (id == "unset") {
			t.Errorf("%s: %s", id, out)
		}
	}
}
