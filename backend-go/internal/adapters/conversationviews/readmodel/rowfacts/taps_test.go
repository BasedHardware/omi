package rowfacts

import (
	"fmt"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/readmodeltest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

// TestRecordedTaps replays the rowfacts taps the recorder took from Python
// (testdata/goldens/taps.json.gz) over each case's seeded documents, with a cold zone cache
// on the case's clock: the value equals Python's, a Python raise is an error, and Go bills no
// more Firestore reads than the tap's firestore_reads. The suggestable_ids taps stored here
// belong to voicefacts, which replays them.
func TestRecordedTaps(t *testing.T) {
	t.Parallel()
	c := crypt.New(readmodeltest.RecorderSecret)
	taps := readmodeltest.Load(t, "testdata/goldens",
		"database.notifications:get_cached_user_time_zone", "utils.agent_capabilities.transcripts:load_entries")
	for i, tap := range taps {
		oracle := tap.Oracle[strings.LastIndex(tap.Oracle, ":")+1:]
		t.Run(fmt.Sprintf("%03d-%s-%s", i, strings.TrimPrefix(tap.Case, "conversations-read-"), oracle), func(t *testing.T) {
			t.Parallel()
			g := readmodeltest.LoadGiven(t, tap.Case)
			in := readmodeltest.Input(t, tap)
			uid, isUID := in["uid"].(string)
			if !isUID {
				t.Fatalf("uid %#v", in["uid"])
			}
			store := &readmodeltest.TenantStore{Owner: uid, Docs: g.Documents}
			b := &readmodel.Budget{MaxDocuments: 25000, ReadDeadline: g.Clock.Add(24 * time.Second)}
			facts := newFacts(store.Get, uid, c, clock.Fixed{T: g.Clock}, NewZoneCache(16), b)
			var got any
			var err error
			switch oracle {
			case "get_cached_user_time_zone":
				var zone *string
				if zone, err = facts.TimeZone(); zone != nil {
					got = *zone
				}
			case "load_entries":
				id, isID := in["conversation_id"].(string)
				if !isID {
					t.Fatalf("conversation_id %#v", in["conversation_id"])
				}
				var rows []any
				if rows, err = facts.Overlay(id, nil); rows != nil {
					got = rows
				}
			}
			if tap.Error != "" {
				if err == nil {
					t.Fatalf("Python raised %s; Go answered %#v", tap.Error, got)
				}
				return
			}
			if err != nil {
				t.Fatalf("Python answered; Go failed: %v", err)
			}
			readmodeltest.Equal(t, tap, got, readmodeltest.Return(t, tap))
			reads, recorded := readmodeltest.Output(t, tap)["firestore_reads"].(int64)
			if !recorded {
				t.Fatal("tap carries no firestore_reads")
			}
			if int64(store.Gets) > reads || int64(b.Charged) > reads {
				t.Fatalf("Go read %d (charged %d); Python billed %d", store.Gets, b.Charged, reads)
			}
		})
	}
	t.Logf("%d rowfacts taps replayed", len(taps))
}
