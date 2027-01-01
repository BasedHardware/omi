package synchttp

import (
	"context"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestVisibleClaimedSource(t *testing.T) {
	c := apitest.CallForTest(t, "owner")
	owner, alias := fields{"id": "card"}, fields{"recording_id": "r", "id": "file"}
	source := fields{"recording": false, "claims": []any{fields{"conversation_id": "card"}}, "audio_files": []any{fields{"id": "file"}}}
	p := AudioPorts{Row: func(_ context.Context, call apix.Call, id string, checkClaims bool) (fields, error) {
		if call.Tenant() != "owner" || id != "r" || !checkClaims {
			t.Fatal("expected a tenant read with all claimant checks")
		}
		return source, nil
	}}
	check := func(trim bool, status int) {
		t.Helper()
		rid, file, _, o, err := p.resolve(t.Context(), c, owner, alias, trim)
		if err != nil || o.Status != status || status == 0 && (rid != "r" || file["id"] != "file") {
			t.Fatal(trim, rid, o.Status, err)
		}
	}
	check(false, 0)
	check(true, 0)
	for _, key := range []string{"v3_audio_erased", "v3_audio_purge_pending"} {
		source[key] = int64(0)
		check(true, 404)
		source[key] = false
		check(true, 0)
	}
	source["deleted_spans"] = []any{fields{"start": "2026-01-01T00:00:00Z", "end": "2026-01-01T00:00:01Z"}}
	check(false, 404)
	check(true, 0)
	source["claims"] = []any{fields{"conversation_id": "other"}}
	check(true, 404)
}
