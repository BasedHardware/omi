package screenframestore

import (
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/transcriptparts"
)

func TestActivityReplayRequiresMatchingFieldsAndTypes(t *testing.T) {
	t.Parallel()
	row := map[string]any{"appName": "Editor", "accountGeneration": int64(1)}
	if !sameActivity(row, row) {
		t.Fatal("identical sync would rewrite the row")
	}
	for _, stored := range []map[string]any{
		{"appName": "Other", "accountGeneration": int64(1)},
		{"appName": "Editor", "accountGeneration": true},
		{"appName": "Editor", "accountGeneration": int64(1), "legacy": true},
		{"appName": []any{}, "accountGeneration": int64(1)},
	} {
		if sameActivity(stored, row) {
			t.Errorf("would skip replacement of %v", stored)
		}
	}
}

func TestTrustedMultipartWindow(t *testing.T) {
	r := makeRig(t)
	r.store.Codec = crypt.New(strings.Repeat("f", 32))
	const owner = "uid-test-frame"
	start := time.Unix(1800000000, 0).UTC()
	lines := make([]any, 97)
	for i := range lines {
		lines[i] = map[string]any{"start": i, "end": i + 1, "text": "spoken"}
	}
	parts, err := transcriptparts.Prepare(r.store.Codec, owner, "c", lines, nil, start)
	if err != nil {
		t.Fatal(err)
	}
	const root = "users/" + owner + "/conversations/c"
	r.seed(t, root, map[string]any{"started_at": start, "finished_at": start.Add(97 * time.Second), "transcript_segments": parts.Manifest, "data_protection_level": "enhanced"})
	call := apitest.CallForTest(t, owner)
	if _, err = r.store.FrameSet(t.Context(), call, "c", "", true); err == nil {
		t.Fatal("missing part accepted")
	}
	for key, blob := range parts.Blobs {
		r.seed(t, root+"/transcript_parts/"+key, map[string]any{"blob": blob})
	}
	set, err := r.store.FrameSet(t.Context(), call, "c", "", true)
	if err != nil || set.Trusted == nil || *set.Trusted != "meeting-content-v1:1800000000000:1800000097000" {
		t.Fatalf("trusted window: %+v %v", set, err)
	}
}
