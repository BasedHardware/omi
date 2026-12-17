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

func TestGrantReuse(t *testing.T) {
	b := api.Batch{ContentID: "content", Conversation: "a"}
	auth := authority{epoch: 2, generation: 1, language: "multi", target: "c", restrictUntil: time.Unix(1, 0), unlimited: true, planOK: true}
	g := auth.grant(b)
	got, ok := granted(g, b)
	if !ok || !got.same(auth) || got.restrictUntil != (time.Time{}) || got.planOK {
		t.Fatalf("grant %+v carried %+v, %v", g, got, ok)
	}
	for name, other := range map[string]api.Batch{
		"content":      {ContentID: "other", Conversation: "a"},
		"target":       {ContentID: "content", Conversation: "checkpoint"},
		"empty":        {},
		"conversation": {ContentID: "content"},
	} {
		if _, ok := granted(g, other); ok {
			t.Errorf("%s: a grant must not cover another request", name)
		}
	}
	for name, a := range map[string]authority{
		"candidate": {generation: 1},
		"handback":  {epoch: 2, handback: true},
	} {
		if a.grant(b) != (api.Grant{}) {
			t.Errorf("%s: only an established owner may carry a grant", name)
		}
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
