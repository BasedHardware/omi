package main

import (
	"slices"
	"testing"

	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"

	"github.com/BasedHardware/omi/backend-go/internal/platform/transcriptparts"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// queued counts the parts waiting in the conversation's retirement marker.
func (b *partsBench) queued(t *testing.T, row session.Session) int {
	t.Helper()
	snap, err := b.db.Raw.Doc("users/" + row.UID + "/conversations/" + row.ConversationID + "/transcript_parts/" + transcriptparts.MarkerID).Get(t.Context())
	if status.Code(err) == codes.NotFound {
		return 0
	}
	if err != nil {
		t.Fatal(err)
	}
	return len(as[map[string]any](t, snap.Data()["parts"]))
}

// New speech lands in the tail, which the parent holds, so saving a growing recording retires
// no part. Only a chunk older than the tail replaces a part: about one per late chunk.
func TestPartsRetireOnlyForLateChunks(t *testing.T) {
	late := []int{100, 300, 500, 700, 900}
	b := openPartsBench(t, true)
	row := b.start(t, "owner-growth", "enhanced", sequence(0, 1200, late...))
	for end := 1200; end <= 1600; end += 20 {
		if err := b.flush(t, &row, sequence(0, end, late...)); err != nil {
			t.Fatalf("flush to %d: %v", end, err)
		}
	}
	if n := b.queued(t, row); n != 0 {
		t.Fatalf("in-order saves queued %d parts", n)
	}
	t.Logf("in-order: 21 saves, %d parts, none retired", len(b.children(t, row)))
	keys := sequence(0, 1600, late...)
	for i, key := range late {
		keys = append(keys, key)
		slices.Sort(keys)
		if err := b.flush(t, &row, keys); err != nil {
			t.Fatal(err)
		}
		if n := b.queued(t, row); n < i+1 || n > 2*(i+1) {
			t.Fatalf("%d late chunks queued %d parts", i+1, n)
		}
	}
	t.Logf("%d late chunks queued %d parts", len(late), b.queued(t, row))
}
