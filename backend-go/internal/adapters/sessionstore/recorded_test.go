package sessionstore

import (
	"fmt"
	"maps"
	"slices"
	"testing"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/platform/audiospans"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func (f coverFixture) conversation(id string, fields map[string]any) {
	f.t.Helper()
	if _, err := f.docs.Raw.Doc("users/owner/conversations/"+id).Set(f.t.Context(), fields); err != nil {
		f.t.Fatal(err)
	}
}

// iPhone is a device ID as the app builds it.
const iPhone = "ios_0123abcd"

// recording is a live recording that starts at start, whose words over the held seconds all landed.
func recording(start float64, held ...span) map[string]any {
	spans := []any{}
	for _, s := range held {
		spans = append(spans, map[string]any{"start": s.start, "end": s.end})
	}
	return map[string]any{"started_at": moment(start), "source": "omi", "client_device_id": iPhone, "has_content": true, "record_sealed_at": start + 0.5,
		"record_units_landed_seal_at": start + 0.5, "record_audio_closed": true, "audio_files": []any{map[string]any{"chunk_spans": spans}}}
}

func with(c map[string]any, key string, value any) map[string]any {
	c = maps.Clone(c)
	c[key] = value
	return c
}

// The owner holds one recording from 50000 to 50040 s.
func TestReleaseSetsAsideOnlyAudioAConversationHolds(t *testing.T) {
	t.Parallel()
	same := recording(49000, span{49000, 51000})
	for name, tc := range map[string]struct {
		conversation map[string]any
		seconds      float64 // set aside; zero is released
	}{
		"the same seconds":                       {same, 40},
		"all but ten of them":                    {recording(49000, span{49000, 50030}), 30},
		"all but eleven of them":                 {recording(49000, span{49000, 50029}), 0},
		"in two files, one of them repeated":     {recording(49000, span{49000, 50010}, span{50005, 50030}), 30},
		"a gap inside the recording":             {recording(49000, span{49000, 50000}, span{50040, 51000}), 0},
		"a second at the edge":                   {recording(49000, span{49000, 50001}), 0},
		"no exact seconds stored":                {recording(49000), 0},
		"a long recording":                       {recording(50000-11*3600, span{49000, 51000}), 40},
		"a deleted recording":                    {with(same, "deleted", true), 40},
		"one that Go joined":                     {with(same, "sync_batch_session_id", "another"), 40},
		"another source":                         {with(same, "source", "phone"), 0},
		"another phone in another room":          {with(same, "client_device_id", "ios_0123abce"), 0},
		"a recording of an unknown phone":        {with(same, "client_device_id", nil), 0},
		"a recording without words":              {with(same, "has_content", false), 0},
		"audio stored, no unit landed":           {with(same, "record_units_landed_seal_at", nil), 0},
		"units landed for an older seal only":    {with(same, "record_sealed_at", 49100.0), 0},
		"a conversation that is no batch lane's": {with(with(same, "record_sealed_at", nil), "record_units_landed_seal_at", nil), 0},
		"another merged into it":                 {with(same, "sync_merged_from", []any{"donor"}), 0},
		"assigned to it, none merged":            {with(same, "sync_merged_from", []any{}), 40},
		"merged in a way not known here":         {with(same, "sync_merged_from", "donor"), 0},
		"kept without its words":                 {with(same, "retained_without_transcription_at", nil), 0},
		"a smart merge's survivor":               {with(same, "smart_merge", map[string]any{"role": "survivor"}), 0},
		"a manual merge":                         {with(same, "external_data", map[string]any{"merge_metadata": map[string]any{"x": 1}}), 0},
		"data of an app":                         {with(same, "external_data", map[string]any{"x": 1}), 40},
		"reopened after the seal":                {with(same, "record_audio_closed", false), 0},
		"an upload still open":                   {with(same, "record_upload_sessions", map[string]any{"s": 1}), 0},
		"every upload closed":                    {with(same, "record_upload_sessions", map[string]any{}), 40},
		"a failed upload":                        {with(same, "record_upload_failed", true), 0},
		"audio missing":                          {with(same, "record_audio_partial", true), 0},
		"a unit without words":                   {with(same, "record_transcription_empty", map[string]any{"version": 1}), 0},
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
	t.Parallel()
	f := newCoverFixture(t)
	f.conversation("c", recording(1000, span{1000, 1040}, span{2000, 2040}))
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

// Without an exact time and an ID that only one phone has nothing shows a repeat, so that audio is released as before.
func TestAudioOfAnUnknownTimeOrPhoneIsNotCompared(t *testing.T) {
	t.Parallel()
	phone := func(id string) string { return `metadata||'{"client_device_id":"` + id + `"}'` }
	for name, tc := range map[string]struct {
		metadata string
		recorded any // the phone of a recording with the same seconds
	}{
		"a guessed time":                         {`metadata||'{"untrusted_capture":true}'`, iPhone},
		"an unknown phone":                       {`metadata-'client_device_id'`, nil},
		"another phone":                          {phone("ios_0123abce"), iPhone},
		"two Android phones with one firmware":   {phone("android_0123abcd"), "android_0123abcd"},
		"two iPhones that were not unlocked yet": {phone("ios_e3b0c442"), "ios_e3b0c442"},
	} {
		t.Run(name, func(t *testing.T) {
			f := newCoverFixture(t)
			f.conversation("c", with(recording(1000, span{1000, 1040}), "client_device_id", tc.recorded))
			admitRecording(t, f.Store, "owner", 1000, 40)
			f.exec("UPDATE session_chunks SET metadata=" + tc.metadata)
			if got := f.release("payment", fullCover, false); got != (PaidRelease{State: "processing", Chunks: 1, Seconds: 40}) {
				t.Fatalf("release = %+v", got)
			}
		})
	}
}

// A short file can be mostly new with only a few seconds of it.
func TestAFileWithMoreNewThanRepeatedAudioIsReleased(t *testing.T) {
	t.Parallel()
	f := newCoverFixture(t)
	f.conversation("c", recording(900, span{900, 1005.5}, span{2000, 2006.5}))
	admitRecording(t, f.Store, "owner", 1000, 12)
	admitRecording(t, f.Store, "owner", 2000, 12)
	if got := f.release("payment", fullCover, false); got != (PaidRelease{State: "processing", Chunks: 1, Seconds: 12, Recorded: 1, RecordedSeconds: 6.5, LeftSeconds: 5.5}) {
		t.Fatalf("release = %+v", got)
	}
}

// crowd fills the time from at with n short recordings, one a second.
func (f coverFixture) crowd(at float64, n int) {
	f.t.Helper()
	writer := f.docs.Raw.BulkWriter(f.t.Context())
	for i := range n {
		start := at + float64(i)
		if _, err := writer.Set(f.docs.Raw.Doc(fmt.Sprintf("users/owner/conversations/%f", start)), recording(start, span{start, start + 1})); err != nil {
			f.t.Fatal(err)
		}
	}
	writer.End()
}

// Audio past the last recording read is not released unchecked. It waits for the next call.
func TestRecordedLookupIsBoundedPerCall(t *testing.T) {
	t.Parallel()
	f := newCoverFixture(t)
	f.crowd(100000, recordedReads)
	f.conversation("next", recording(100900, span{100900, 101000}))
	for _, start := range []float64{100700, 100850, 100900} {
		admitRecording(t, f.Store, "owner", start, 40)
	}
	if got := f.release("one", fullCover, false); got != (PaidRelease{State: "processing", Chunks: 1, Seconds: 40, Recorded: 1, RecordedSeconds: 40, OverLimit: 1}) {
		t.Fatalf("first = %+v", got)
	}
}

// The oldest chunk always gets an answer, so more recordings than a call reads cannot block the owner.
func TestACrowdedHalfDayDoesNotBlockTheRelease(t *testing.T) {
	t.Parallel()
	f := newCoverFixture(t)
	f.crowd(100000, recordedReads+5)
	for _, start := range []float64{102000, 900000} {
		admitRecording(t, f.Store, "owner", start, 40)
	}
	if got := f.release("one", fullCover, false); got != (PaidRelease{State: "processing", Chunks: 1, Seconds: 40, OverLimit: 1}) {
		t.Fatalf("first = %+v", got)
	}
	if got := f.release("two", fullCover, false); got != (PaidRelease{State: "processing", Chunks: 1, Seconds: 40}) {
		t.Fatalf("second = %+v", got)
	}
}

// Chunks days apart each need a query, so a call stops at a number of them.
func TestRecordedQueriesAreBoundedPerCall(t *testing.T) {
	t.Parallel()
	f := newCoverFixture(t)
	const day = 86400.0
	for i := range recordedWindows + 2 {
		admitRecording(t, f.Store, "owner", float64(i+1)*day, 40)
	}
	last := (recordedWindows + 2) * day
	f.conversation("last", recording(last, span{last, last + 40}))
	if got := f.release("one", fullCover, false); got.Chunks != recordedWindows || got.Recorded != 0 || got.OverLimit != 2 {
		t.Fatalf("first = %+v", got)
	}
	if got := f.release("two", fullCover, false); got.Chunks != 1 || got.Recorded != 1 || got.OverLimit != 0 {
		t.Fatalf("second = %+v", got)
	}
}

func TestPackedRecordedCoverage(t *testing.T) {
	t.Parallel()
	look := recordingLook{limit: 2, audio: map[capture][]span{}, waiting: map[capture][]span{}}
	row := docstore.ScanRow{Fields: recording(10)}
	row.Fields["audio_files"] = []any{map[string]any{"chunk_timestamps": []any{10.1249, 12.5}, "chunk_spans": "z1:eJxzUHFgAAEH9QMQWpMBQms3gGkAOpEDIA=="}}
	if _, err := look.record(row); err != nil {
		t.Fatal(err)
	}
	if !slices.Equal(look.audio[recordedBy(row)], []span{{10.125, 11.875}, {12.5, 13.75}}) {
		t.Fatal("incorrect held audio coverage")
	}
	var store Store
	reg := prometheus.NewRegistry()
	if err := store.RegisterAudioEvents(reg); err != nil {
		t.Fatal(err)
	}
	look.onDamage = store.ObserveDamage
	const metric = "omi_go_batch_session_audio_damaged_total"
	before := audioTotals(t, reg)[metric]
	row.Fields["audio_files"] = []any{map[string]any{"chunk_timestamps": []any{10.1249}, "chunk_spans": "z1:bad"}}
	if stop, err := look.record(row); stop || err != nil {
		t.Fatal("damaged recording stopped scan", err)
	}
	wantAudio(t, reg, map[string]float64{metric: before + 1})
}

func TestDamagedRecordingHoldsOnlyOverlappingAudio(t *testing.T) {
	t.Parallel()
	f := newCoverFixture(t)
	for _, start := range []float64{50000, 50100, 50200, 50300} {
		admitRecording(t, f.Store, "owner", start, 40)
	}
	bad := func(at float64) map[string]any {
		row := recording(at)
		row["finished_at"] = moment(at + 40)
		row["audio_files"] = []any{map[string]any{"chunk_timestamps": []any{at}, "chunk_spans": "z1:bad"}}
		return row
	}
	f.conversation("damaged", bad(50000))
	f.conversation("gone", with(bad(50100), "deleted", true))
	f.conversation("recorded", recording(50200, span{50200, 50240}))
	if got := f.release("one", fullCover, false); got.Chunks != 1 || got.Recorded != 1 || got.OverLimit != 2 {
		t.Fatalf("release = %+v", got)
	}
	f.conversation("damaged", recording(50000, span{50000, 50040}))
	f.conversation("gone", with(recording(50100, span{50100, 50140}), "deleted", true))
	if got := f.release("two", fullCover, false); got.Recorded != 2 || got.OverLimit != 0 {
		t.Fatalf("after repair = %+v", got)
	}
}

func TestDisplayDamageIsMetered(t *testing.T) {
	t.Parallel()
	var store Store
	reg := prometheus.NewRegistry()
	// apid registers the counter before wiring the session store.
	reg.MustRegister(audiospans.NewDamageCounter())
	if err := store.RegisterAudioEvents(reg); err != nil {
		t.Fatal(err)
	}
	const name = "omi_go_batch_session_audio_damaged_total"
	before := audioTotals(t, reg)[name]
	audiospans.ForDisplay(map[string]any{"audio_files": []any{map[string]any{"chunk_spans": "z1:bad"}}}, store.ObserveDamage)
	wantAudio(t, reg, map[string]float64{name: before + 1})
}

func damagedRangeRow(at, finish float64, stamps ...float64) map[string]any {
	keys := []any{}
	for _, s := range stamps {
		keys = append(keys, s)
	}
	row := recording(at)
	row["finished_at"] = moment(finish)
	row["audio_files"] = []any{map[string]any{"chunk_timestamps": keys, "chunk_spans": "z1:bad"}}
	return row
}

// Sound is stored at 50060 (the plain key says so) but the row's finished_at is 50040.
func TestDamagedSoundPastFinishedAt(t *testing.T) {
	t.Parallel()
	f := newCoverFixture(t)
	admitRecording(t, f.Store, "owner", 50060, 40)
	f.conversation("damaged", damagedRangeRow(50000, 50040, 50000, 50060))
	if got := f.release("one", fullCover, false); got.Chunks != 0 {
		t.Fatalf("released a second copy of stored sound: %+v", got)
	}
}

// A merged card can cover hours beyond the damaged alias.
func TestDamagedDerivedCardDoesNotHoldRecording(t *testing.T) {
	t.Parallel()
	f := newCoverFixture(t)
	admitRecording(t, f.Store, "owner", 58000, 40)
	card := damagedRangeRow(50000, 60000, 50000)
	card["v3_derived"], card["recording"] = true, false
	delete(card, "record_sealed_at")
	delete(card, "record_units_landed_seal_at")
	f.conversation("card", card)
	if got := f.release("one", fullCover, false); got.Chunks != 1 {
		t.Fatalf("a card's damaged alias holds audio 8000 s away: %+v", got)
	}
}

func TestDamagedSoundWithoutKeysOrDuration(t *testing.T) {
	t.Parallel()
	f := newCoverFixture(t)
	admitRecording(t, f.Store, "owner", 50060, 40)
	admitRecording(t, f.Store, "owner", 50100, 40)
	row := damagedRangeRow(50000, 50040)
	row["audio_files"] = []any{map[string]any{"started_at": moment(50000), "chunk_timestamps": []any{"bad"}, "duration": "bad", "chunk_spans": "z1:bad"}}
	f.conversation("damaged", row)
	if got := f.release("one", fullCover, false); got.Chunks != 1 || got.OverLimit != 1 {
		t.Fatalf("only the minute after finish should wait: %+v", got)
	}
}
