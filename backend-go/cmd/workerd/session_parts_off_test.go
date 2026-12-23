package main

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/transcriptparts"
)

// Turning the switch off stops new promotions only. A conversation already in parts keeps
// taking late and new words in parts, read back exactly as with the switch on, while a new
// oversized session is refused as before.
func TestPartsSwitchOffKeepsAMultipartConversationGrowing(t *testing.T) {
	keys := sequence(0, longSession, 700)
	off, on := openPartsBench(t, true), openPartsBench(t, true)
	row, twin := off.start(t, "owner-off-later", "enhanced", keys), on.start(t, "owner-off-later", "enhanced", keys)
	for _, b := range []*partsBench{off, on} {
		r := &row
		if b == on {
			r = &twin
		}
		if err := b.flush(t, r, keys); err != nil {
			t.Fatal(err)
		}
	}
	off.writer.PartsEnabled = nil
	more := sequence(0, longSession+60)
	if err := off.flush(t, &row, more); err != nil {
		t.Fatalf("switched off: %v", err)
	}
	if err := on.flush(t, &twin, more); err != nil {
		t.Fatal(err)
	}
	if !transcriptparts.Is(off.doc(t, row)["transcript_segments"]) || off.queued(t, row) == 0 {
		t.Fatal("the late chunk did not replace a part while switched off")
	}
	sameSegments(t, off.read(t, row), on.read(t, twin))

	fresh := off.start(t, "owner-new-while-off", "enhanced", keys)
	if err := off.flush(t, &fresh, keys); err == nil || transcriptparts.Is(off.doc(t, fresh)["transcript_segments"]) {
		t.Fatalf("a new conversation was promoted while switched off: %v", err)
	}
}
