package syncintake

import (
	"errors"
	"testing"
	"time"

	api "github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

type liveTenant string

func (l liveTenant) Tenant() string { return string(l) }
func (liveTenant) Err() error       { return nil }

func TestResolveTargetMergedDonor(t *testing.T) {
	b := docstoretest.Open(t)
	const uid = "owner"
	for id, data := range map[string]row{
		"donor":    {"deleted": true, "sync_merged_into": "survivor", "record_lane_owner": "old"},
		"survivor": {"language": "en"},
		"deleted":  {"deleted": true},
		"cycle":    {"deleted": true, "sync_merged_into": "cycle"},
		"owned":    {"record_lane_owner": "current"},
	} {
		if _, err := b.Raw.Doc("users/"+uid+"/conversations/"+id).Set(t.Context(), data); err != nil {
			t.Fatal(err)
		}
	}
	err := b.Store.FencedRead(t.Context(), liveTenant(uid), uid, func(tx *docstore.Tx) error {
		target, id, err := resolveTarget(tx, uid, "donor")
		if err != nil || id != "survivor" || target["language"] != "en" {
			t.Errorf("donor resolved to %q, %v, error %v", id, target, err)
		}
		for source, want := range map[string]error{
			"deleted": api.ErrPrivacyBlocked, "cycle": api.ErrPrivacyBlocked, "owned": api.ErrUnavailable,
		} {
			if _, _, err := resolveTarget(tx, uid, source); !errors.Is(err, want) {
				t.Errorf("%s: got %v, want %v", source, err, want)
			}
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
}

// TestRecheckComparesCustody: the pre-SQL fence refuses any custody change
// since the pre-staging read, but policy and plan facts are read fresh.
func TestRecheckComparesCustody(t *testing.T) {
	auth := authority{epoch: 2, generation: 1, language: "multi", target: "c", restrictUntil: time.Unix(1, 0), unlimited: true}
	if !(authority{epoch: 2, generation: 1, language: "multi", target: "c", planOK: true}).same(auth) {
		t.Fatal("policy and plan facts are not custody")
	}
	for name, next := range map[string]authority{
		"generation": {epoch: 2, generation: 2, language: "multi", target: "c"},
		"epoch":      {epoch: 3, generation: 1, language: "multi", target: "c"},
		"target":     {epoch: 2, generation: 1, language: "multi", target: "d"},
		"language":   {epoch: 2, generation: 1, language: "en", target: "c"},
		"handback":   {epoch: 2, generation: 1, language: "multi", target: "c", handback: true},
	} {
		if next.same(auth) {
			t.Errorf("%s change must fail the recheck", name)
		}
	}
}
