package updates_test

import (
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
)

func TestMacBetaLegacyRequiresAnAbsentPointer(t *testing.T) {
	lists := feedLists(updates.FeedDesktop, load(t).releases(4))
	absent := &world{lists: lists}
	blocked := &world{lists: lists, pointers: map[rules.Channel]updates.PointerLookup{
		rules.Beta: {Miss: rules.MissInvalid}, rules.Stable: {Miss: rules.MissInvalid},
	}}
	for _, tc := range []struct {
		r     request
		asset string
	}{
		{get("/v2/desktop/appcast.xml", "identity", "beta"), "Omi.Beta.zip"},
		{get("/v2/desktop/download/latest", "channel", "beta"), "omi-beta.dmg"},
		{get("/v2/desktop/download/beta"), "omi-beta.dmg"},
	} {
		if got := absent.serve(t, tc.r); got.status != 200 || !strings.Contains(got.text, tc.asset) {
			t.Fatalf("%s missing legacy release", tc.r.pattern)
		}
		if got := blocked.serve(t, tc.r); got.status >= 500 || strings.Contains(got.text, tc.asset) || strings.Contains(got.text, "<item>") {
			t.Errorf("%s offered legacy Beta", tc.r.pattern)
		}
	}
	for _, r := range []request{get("/v2/desktop/appcast.xml"), get("/v2/desktop/download/latest")} {
		want, got := absent.serve(t, r), blocked.serve(t, r)
		if got.status != 200 || got.text != want.text {
			t.Errorf("%s changed Stable", r.pattern)
		}
	}
}
