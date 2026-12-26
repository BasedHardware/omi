package voicefacts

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

// TestRecordedTaps replays the suggestable_ids taps the recorder took from Python (stored with
// the rowfacts taps) over each case's seeded documents on the case's clock: the id set equals
// Python's, a Python raise is an error, and Go bills no more Firestore reads than the tap's
// firestore_reads.
func TestRecordedTaps(t *testing.T) {
	t.Parallel()
	c := crypt.New(readmodeltest.RecorderSecret)
	taps := readmodeltest.Load(t, "../rowfacts/testdata/goldens", "database.recurring_voices:suggestable_ids")
	for i, tap := range taps {
		t.Run(fmt.Sprintf("%03d-%s", i, strings.TrimPrefix(tap.Case, "conversations-read-")), func(t *testing.T) {
			t.Parallel()
			g := readmodeltest.LoadGiven(t, tap.Case)
			uid, isUID := readmodeltest.Input(t, tap)["uid"].(string)
			if !isUID {
				t.Fatal("tap has no uid")
			}
			store := &readmodeltest.TenantStore{Owner: uid, Docs: g.Documents}
			b := &readmodel.Budget{MaxDocuments: 25000, ReadDeadline: g.Clock.Add(24 * time.Second)}
			got, err := memo(func() (map[string]bool, error) {
				return suggestable(store.Get, uid, c, clock.Fixed{T: g.Clock}, b)
			})()
			if tap.Error != "" {
				if err == nil {
					t.Fatalf("Python raised %s; Go answered %v", tap.Error, got)
				}
				return
			}
			if err != nil {
				t.Fatalf("Python answered; Go failed: %v", err)
			}
			// Python returns a set; the recorder wrote it as a list.
			list, isList := readmodeltest.Return(t, tap).([]any)
			if !isList {
				t.Fatalf("return %#v", readmodeltest.Return(t, tap))
			}
			want := map[string]any{}
			for _, id := range list {
				name, isName := id.(string)
				if !isName {
					t.Fatalf("voice id %#v", id)
				}
				want[name] = true
			}
			ids := map[string]any{}
			for id := range got {
				ids[id] = true
			}
			readmodeltest.Equal(t, tap, ids, want)
			reads, recorded := readmodeltest.Output(t, tap)["firestore_reads"].(int64)
			if !recorded {
				t.Fatal("tap carries no firestore_reads")
			}
			if int64(store.Gets) > reads || int64(b.Charged) > reads {
				t.Fatalf("Go read %d (charged %d); Python billed %d", store.Gets, b.Charged, reads)
			}
		})
	}
	t.Logf("%d suggestable_ids taps replayed", len(taps))
}
