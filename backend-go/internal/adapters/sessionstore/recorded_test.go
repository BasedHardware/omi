package sessionstore

import (
	"fmt"
	"maps"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func (f coverFixture) conversation(id string, fields map[string]any) {
	f.t.Helper()
	if _, err := f.docs.Raw.Doc("users/owner/conversations/"+id).Set(f.t.Context(), fields); err != nil {
		f.t.Fatal(err)
	}
}

// recording is a conversation from start to end that holds the given seconds of audio.
func recording(start, end float64, held ...span) map[string]any {
	c := map[string]any{"started_at": moment(start), "finished_at": moment(end), "source": "omi", "has_content": true}
	var spans []any
	for _, s := range held {
		spans = append(spans, map[string]any{"start": s.start, "end": s.end})
	}
	if spans != nil {
		c["audio_files"] = []any{map[string]any{"chunk_spans": spans}}
	}
	return c
}

func with(c map[string]any, key string, value any) map[string]any {
	c = maps.Clone(c)
	c[key] = value
	return c
}

// The owner holds one recording from 50000 to 50040 s.
func TestReleaseSetsAsideOnlyAudioAConversationHolds(t *testing.T) {
	same := recording(49000, 51000, span{49000, 51000})
	for name, tc := range map[string]struct {
		conversation map[string]any
		seconds      float64 // set aside; zero is released
	}{
		"the same seconds":                   {same, 40},
		"half of them":                       {recording(49000, 51000, span{49000, 50020}), 20},
		"in two files, one of them repeated": {recording(49000, 51000, span{49000, 50010}, span{50005, 50020}), 20},
		"a gap inside the conversation":      {recording(49000, 51000, span{49000, 50000}, span{50040, 51000}), 0},
		"a second at the edge":               {recording(49000, 50001, span{49000, 50001}), 0},
		"no exact seconds stored":            {recording(49000, 51000), 40},
		"a long recording":                   {recording(50000-11*3600, 51000, span{49000, 51000}), 40},
		"a deleted conversation":             {with(same, "deleted", true), 40},
		"another device's recording":         {with(same, "source", "phone"), 0},
		"a Home tile":                        {with(same, "v3_derived", true), 0},
		"a recording without words":          {with(same, "has_content", false), 0},
		"Go's own conversation":              {with(same, "sync_batch_session_id", "c"), 0},
		"Go's own, merged with others":       {with(with(same, "sync_batch_session_id", "c"), "has_merged_sources", true), 40},
		"a live one that Go joined":          {with(same, "sync_batch_session_id", "another"), 40},
	} {
		t.Run(name, func(t *testing.T) {
			f := newCoverFixture(t)
			f.conversation("c", tc.conversation)
			for state, expired := range map[string]bool{"held": false, "expired": true} {
				f.exec("DELETE FROM session_chunks")
				f.exec("DELETE FROM sessions")
				admitRecording(t, f.Store, "owner", 50000, 40)
				if expired {
					f.expireThrough("owner", 50000)
				}
				want := PaidRelease{State: "processing", Chunks: 1, Seconds: 40}
				if expired {
					want.Reopened = 1
				}
				if tc.seconds > 0 {
					want = PaidRelease{State: "none", Recorded: 1, RecordedSeconds: tc.seconds, LeftSeconds: 40 - tc.seconds}
				}
				if got := f.release(state, fullCover, false); got != want {
					t.Fatalf("%s = %+v, want %+v", state, got, want)
				}
			}
		})
	}
}

func TestAudioSetAsideStaysClosedUntilAnOperatorClearsIt(t *testing.T) {
	f := newCoverFixture(t)
	f.conversation("c", recording(1000, 2040, span{1000, 1040}, span{2000, 2040}))
	for _, start := range []float64{1000, 2000, 3000} {
		admitRecording(t, f.Store, "owner", start, 40)
	}
	f.expire("owner")
	left := session.AllowanceClaim{Seconds: 100}
	want := PaidRelease{State: "processing", Chunks: 1, Seconds: 40, Recorded: 2, RecordedSeconds: 80}
	const aside = `SELECT count(*) FROM session_chunks WHERE state='failed' AND metadata->'already_recorded'='40'::jsonb
 AND settled_at>=allowance_deadline AND object_uri IS NOT NULL AND staging_purge_at IS NULL`
	if got := f.release("payment", left, true); got != want || f.one(aside) != 0 {
		t.Fatalf("dry run = %+v", got)
	}
	if got := f.release("payment", left, false); got != want || f.one(aside) != 2 || f.one(monthlyReserved) != 40 {
		t.Fatalf("release = %+v, %v aside, %v reserved", got, f.one(aside), f.one(monthlyReserved))
	}
	if n := f.transcribe(4); n != 1 {
		t.Fatalf("transcribed %d", n)
	}
	if due := f.due(); due != nil {
		t.Fatalf("the review would ask for them again: %v", due)
	}
	if got := f.release("later", left, false); got != (PaidRelease{State: "none"}) {
		t.Fatalf("later = %+v", got)
	}
	f.exec(`UPDATE session_chunks SET metadata=metadata||'{"already_recorded":0}' WHERE capture_start_s=1000`)
	if got := f.release("cleared", left, false); got != (PaidRelease{State: "processing", Chunks: 1, Seconds: 40, Reopened: 1}) {
		t.Fatalf("cleared = %+v", got)
	}
}

// A guessed time cannot show a repeat, so that audio is released as before.
func TestAudioWithAGuessedTimeIsNotCompared(t *testing.T) {
	f := newCoverFixture(t)
	f.conversation("c", recording(1000, 1040, span{1000, 1040}))
	admitRecording(t, f.Store, "owner", 1000, 40)
	f.exec(`UPDATE session_chunks SET metadata='{"untrusted_capture":true}'`)
	if got := f.release("payment", fullCover, false); got != (PaidRelease{State: "processing", Chunks: 1, Seconds: 40}) {
		t.Fatalf("release = %+v", got)
	}
}

// Audio past the last conversation read is not released unchecked. It waits for the next call.
func TestRecordedLookupIsBoundedPerCall(t *testing.T) {
	f := newCoverFixture(t)
	writer := f.docs.Raw.BulkWriter(t.Context())
	for i := range recordedReads {
		at := float64(100000 + i)
		if _, err := writer.Set(f.docs.Raw.Doc(fmt.Sprintf("users/owner/conversations/%04d", i)), recording(at, at+1, span{at, at + 1})); err != nil {
			t.Fatal(err)
		}
	}
	writer.End()
	f.conversation("next", recording(100900, 101000, span{100900, 101000}))
	for _, start := range []float64{100700, 100850, 100900} {
		admitRecording(t, f.Store, "owner", start, 40)
	}
	if got := f.release("one", fullCover, false); got != (PaidRelease{State: "processing", Chunks: 1, Seconds: 40, Recorded: 1, RecordedSeconds: 40, OverLimit: 1}) {
		t.Fatalf("first = %+v", got)
	}
}
