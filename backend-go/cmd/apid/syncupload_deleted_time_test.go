package main

import (
	"net/http"
	"testing"
	"time"
)

// The configured handler, a real multipart upload and the stored time: an owner who deleted everything is
// Python's to answer, and Go keeps nothing of that upload.
func TestOrdinaryUploadAsksForTheDeletedTime(t *testing.T) {
	for _, tc := range []struct {
		mode    string
		routes  SelectionMode
		deleted bool
		taken   bool
	}{
		{mode: "", routes: ModeRoutes, deleted: true, taken: true},
		{mode: "off", routes: ModeRoutes, deleted: true, taken: true},
		{mode: "on", routes: ModeRoutes, taken: true},
		{mode: "on", routes: ModeRoutes, deleted: true},
		{mode: "on", routes: ModeFull, deleted: true},
	} {
		t.Run(tc.mode, func(t *testing.T) {
			t.Setenv("DELETED_TIME_ENABLED", tc.mode)
			f := openUpload(t)
			if tc.deleted {
				at := time.Now().Add(-time.Minute)
				f.put(t, "users/"+uploadOwner+"/deletion_times/current", map[string]any{
					"version": 1, "revision": 1, "spans": []any{map[string]any{"start": nil, "end": at}}})
			}
			f.openMarks(t, "")
			f.put(t, "rollout_cohorts/phone-upload-retry", map[string]any{"schema_version": 1, "environment": "prod", "open": true, "percent": 100, "chunks_per_minute": 8})
			t.Setenv("SYNC_LEDGER_FENCE_MODE", "legacy")
			f.b.mode = tc.routes
			f.bind(t)
			out := f.post(t, fixture(t, "pcm"), "")
			if (out.Code == http.StatusAccepted) != tc.taken {
				t.Fatalf("HTTP %d %s", out.Code, out.Body)
			}
			if tc.taken {
				f.counts(t, 1, 1)
				return
			}
			f.counts(t, 0, 0)
			if len(f.objects.staged) != 0 {
				t.Fatalf("%d stored objects", len(f.objects.staged))
			}
		})
	}
}
