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
	last, next, err := f.CoverDue(t.Context(), next, 1)
	if err != nil || len(last) != 0 || next != "" {
		t.Fatalf("end = %v %q %v", last, next, err)
	}
}

// Fair use reads fresh speech as today's, and a release can hold days of it.
func TestReleasedSpeechIsNotCountedAsFresh(t *testing.T) {
	for _, expired := range []bool{false, true} {
		f := newCoverFixture(t)
		admitRecording(t, f.Store, "owner", 1000, 40)
		f.exec(`UPDATE session_chunks SET metadata=COALESCE(metadata,'{}'::jsonb)||'{"fresh":true}'`)
		if expired {
			f.expire("owner")
		}
		if got := f.release("cover", fullCover, false); got.Chunks == 0 {
			t.Fatalf("expired %t: release = %+v", expired, got)
		}
		f.transcribe(5)
		all, fresh, _, err := f.OwnerSpeech(t.Context(), "owner")
		if err != nil || len(all) != 1 || len(fresh) != 0 {
			t.Fatalf("expired %t: all = %v, fresh = %v, %v", expired, all, fresh, err)
		}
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

func TestCoverDueSkipsExpiredAudioWithNoAttemptsLeft(t *testing.T) {
	f := newCoverFixture(t)
	admitRecording(t, f.Store, "owner", 1000, 40)
	f.expire("owner")
	f.exec(`UPDATE session_chunks SET attempts=2 WHERE uid='owner'`)
	if owners := f.due(); !slices.Equal(owners, []string{"owner"}) {
		t.Fatalf("one attempt left: %v", owners)
	}
	f.exec(`UPDATE session_chunks SET attempts=3 WHERE uid='owner'`)
	if owners := f.due(); len(owners) != 0 {
		t.Fatalf("no attempts left: %v", owners)
	}
}
