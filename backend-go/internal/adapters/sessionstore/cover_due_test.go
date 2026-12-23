package sessionstore

import (
	"slices"
	"testing"
)

func TestCoverDueWalksEveryOwnerInPages(t *testing.T) {
	f := newCoverFixture(t)
	admitRecording(t, f.Store, "neighbour", 1000, 40)
	admitRecording(t, f.Store, "owner", 1000, 40)
	f.expire("owner")
	first, next, err := f.CoverDue(t.Context(), "", 1)
	if err != nil || len(first) != 0 || next != "neighbour" { // nothing at risk still moves the walk on
		t.Fatalf("first = %v %q %v", first, next, err)
	}
	second, next, err := f.CoverDue(t.Context(), next, 1)
	if err != nil || len(second) != 1 || second[0].UID != "owner" || next != "owner" {
		t.Fatalf("second = %v %q %v", second, next, err)
	}
	if last, next, err := f.CoverDue(t.Context(), next, 1); err != nil || len(last) != 0 || next != "" {
		t.Fatalf("end = %v %q %v", last, next, err)
	}
}

func TestCoverDueListsOwnersAtRiskOldestAudioFirst(t *testing.T) {
	f := newCoverFixture(t)
	admitRecording(t, f.Store, "owner", 1000, 40)
	admitRecording(t, f.Store, "neighbour", 1000, 40)
	if owners := f.due(); len(owners) != 0 { // both are due in six days
		t.Fatalf("early = %v", owners)
	}
	const soon = `UPDATE session_chunks SET allowance_deadline=statement_timestamp()+interval '23 hours',received_at=received_at-$2::float8*interval '1 day' WHERE uid=$1`
	f.exec(soon, "owner", 5)
	if owners := f.due(); !slices.Equal(owners, []string{"owner"}) {
		t.Fatalf("due = %v", owners)
	}
	f.exec(soon, "neighbour", 6)
	if owners := f.due(); !slices.Equal(owners, []string{"neighbour", "owner"}) {
		t.Fatalf("order = %v", owners)
	}
}
