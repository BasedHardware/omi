package screenframestore

import (
	"net/http"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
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

// The owner's routes sign no picture of a withdrawn recording, and its sharing cannot change.
func TestScreenshotsOfAWithdrawnRecordingAreNotSigned(t *testing.T) {
	t.Parallel()
	r := makeRig(t)
	now := r.store.Clock.Now()
	const signed = "https://screenshots.invalid/"
	r.seed(t, "users/"+testOwner, map[string]any{"meeting_note_screenshots_enabled": true})
	for id, value := range map[string]any{"flag": true, "stamp": now, "unset": false} {
		conv, route, shown := "users/"+testOwner+"/conversations/"+id, "/v1/conversations/"+id+"/", id == "unset"
		r.seed(t, conv, map[string]any{"id": id, "started_at": now, "finished_at": now, "v3_owner_deleted": value})
		for _, frame := range []string{"f", "g"} {
			r.seed(t, conv+"/screen_frames/"+frame, map[string]any{"id": frame, "role": "strip", "captured_at": now, "storage_bucket": testBucket})
		}
		if out := string(r.want(t, http.MethodGet, route+"screenshots", testOwner, "", http.StatusOK)); strings.Contains(out, signed) != shown {
			t.Errorf("%s read: %s", id, out)
		}
		for _, trusted := range []bool{false, true} {
			call := apitest.CallForTest(t, testOwner)
			if set, err := r.store.FrameSet(t.Context(), call, id, testBucket, trusted); err != nil || (len(set.Frames) != 0) != shown {
				t.Errorf("%s trusted=%v: %d frames, %v", id, trusted, len(set.Frames), err)
			}
		}
		for _, body := range []string{`{"enabled":true}`, `{"enabled":false}`} {
			want := http.StatusNotFound
			if shown {
				want = http.StatusOK
			}
			if out := string(r.want(t, http.MethodPatch, route+"screenshot-sharing", testOwner, body, want)); strings.Contains(out, signed) != shown {
				t.Errorf("%s sharing: %s", id, out)
			}
		}
		row, err := r.bench.Raw.Doc(conv).Get(t.Context())
		if err != nil {
			t.Fatal(err)
		}
		if _, changed := row.Data()["screenshot_sharing_enabled"]; changed != shown {
			t.Errorf("%s: sharing stored %v", id, changed)
		}
		// The owner can still delete a picture. The answer signs none of the others.
		if out := string(r.want(t, http.MethodDelete, route+"screenshots/f", testOwner, "", http.StatusOK)); strings.Contains(out, signed) != shown {
			t.Errorf("%s delete: %s", id, out)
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
