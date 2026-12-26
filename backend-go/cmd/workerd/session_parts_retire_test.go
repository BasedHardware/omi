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
	t.Parallel()
	late := []int{4, 8, 12}
	b := openPartsBench(t, true)
	row := b.start(t, "owner-growth", "enhanced", sequence(0, 30, late...))
	for _, end := range []int{30, 38} { // the first saves in parts, the second grows past a part
		if err := b.flush(t, &row, sequence(0, end, late...)); err != nil {
			t.Fatalf("flush to %d: %v", end, err)
		}
	}
	if !transcriptparts.Is(b.doc(t, row)["transcript_segments"]) {
		t.Fatal("the growing recording was never stored in parts")
	}
	if n := b.queued(t, row); n != 0 {
		t.Fatalf("in-order saves queued %d parts", n)
	}
	t.Logf("in-order: 2 saves, %d parts, none retired", len(b.children(t, row)))
	keys := sequence(0, 38, late...)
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

// Readers of standard rows open the inline field directly, so a standard recording past the
// limit is refused as before with the switch on, and its earlier text stays inline.
func TestStandardSessionNeverMovesIntoParts(t *testing.T) {
	t.Parallel()
	b := openPartsBench(t, true)
	row := b.start(t, "owner-standard", "standard", sequence(0, 10))
	before := b.read(t, row)
	if err := b.flush(t, &row, sequence(0, 3*longSession)); err == nil || transcriptparts.Is(b.doc(t, row)["transcript_segments"]) {
		t.Fatalf("an oversized standard transcript was stored in parts: %v", err)
	}
	if len(b.children(t, row)) != 0 {
		t.Fatal("a refused standard save left parts")
	}
	sameSegments(t, b.read(t, row), before)
}
