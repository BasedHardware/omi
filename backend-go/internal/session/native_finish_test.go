package session

import (
	"encoding/json"
	"errors"
	"testing"
	"time"
)

const (
	finishOwner = "owner"
	finishCID   = "capture"
	finishJob   = "job"
)

var finishNow = time.Date(2026, 11, 5, 0, 0, 0, 0, time.UTC)

func seal() float64 { return float64(finishNow.Unix()) }

// completedRecording is the Python test fixture capture() after completion.
func completedRecording() RecordRow {
	return RecordRow{
		ID: finishCID, Status: "completed", LaneOwner: RecordLaneOwner, PrivateCloudSync: true,
		ProtectionLevel: "standard", FinalizationJobID: finishJob, FinalizationRevision: IntValue(3),
		Recording: true, FinishedAt: finishNow, AudioClosed: true, UploadRevision: IntValue(7),
		SealedAt: seal(), ProjectionRevision: 2,
		Intent: &FinishIntent{JobID: finishJob, Revision: IntValue(3), FinishedAt: finishNow},
	}
}

func TestUploadRevisionUsesAdmissionFieldsNotCurrentRow(t *testing.T) {
	cases := []struct {
		name string
		job  FinishUnit
		want int64
		ok   bool
	}{
		{"explicit", FinishUnit{InputRevision: IntValue(7)}, 7, true},
		{"legacy only", FinishUnit{LegacyInputRevision: IntValue(7)}, 0, false},
		{"legacy boolean", FinishUnit{InputRevision: IntValue(1), LegacyInputRevision: IntOf(true)}, 0, false},
		{"legacy disagrees", FinishUnit{InputRevision: IntValue(8), LegacyInputRevision: IntValue(7)}, 0, false},
		{"legacy agrees", FinishUnit{InputRevision: IntValue(8), LegacyInputRevision: IntValue(8)}, 8, true},
		{"legacy null", FinishUnit{InputRevision: IntValue(8), LegacyInputRevision: IntOf(nil)}, 8, true},
		{"zero", FinishUnit{InputRevision: IntValue(0)}, 0, false},
		{"float", FinishUnit{InputRevision: IntOf(7.0)}, 0, false},
		{"absent", FinishUnit{}, 0, false},
	}
	for _, c := range cases {
		got, ok := UploadRevision(c.job)
		if got != c.want || ok != c.ok {
			t.Errorf("%s: got %d,%v", c.name, got, ok)
		}
	}
}

func TestReceiptsMatchOriginalDestinations(t *testing.T) {
	ready := Receipt{State: "ready", ConversationID: finishCID}
	if !ReceiptsMatch(finishCID, []Receipt{ready, ready}) || ReceiptsMatch(finishCID, nil) {
		t.Fatal("ready receipts on the target must match and an empty set must not")
	}
	for name, change := range map[string]func(*Receipt){
		"redirected":  func(r *Receipt) { r.ConversationID = "redirected" },
		"persisted":   func(r *Receipt) { r.State = "persisted" },
		"quarantined": func(r *Receipt) { r.State = "quarantined" },
		"superseded":  func(r *Receipt) { r.Disposition = "superseded" },
		"deleted":     func(r *Receipt) { r.PrivacyReason = "conversation_deleted" },
		"rollover":    func(r *Receipt) { r.SizeRollover = true },
	} {
		other := ready
		change(&other)
		if ReceiptsMatch(finishCID, []Receipt{ready, other}) {
			t.Errorf("%s receipt matched", name)
		}
	}
}

func TestReadyPatchBindsToTheCurrentSealAndIntent(t *testing.T) {
	row := completedRecording()
	patch, ok := NewReadyPatch(row, 7, seal(), finishNow)
	if !ok || patch.ReadyRevision != 7 || patch.Proof.Seal != seal() || patch.Proof.Intent != row.Intent ||
		!patch.PendingSince.Equal(finishNow) {
		t.Fatalf("patch %+v %v", patch, ok)
	}
	earlier := finishNow.Add(-time.Minute)
	row.PendingSince = earlier
	if again, _ := NewReadyPatch(row, 7, seal(), finishNow); !again.PendingSince.Equal(earlier) {
		t.Fatal("an existing pending clock must be kept")
	}
	row.PendingSince, row.ReadyRevision = time.Time{}, IntOf(nil)
	if _, ok := NewReadyPatch(row, 7, seal(), finishNow); !ok {
		t.Fatal("a null ready revision is unset")
	}
	refusals := map[string]func(*RecordRow){
		"already ready":     func(r *RecordRow) { *r = patch.apply(*r) },
		"deleted":           func(r *RecordRow) { r.Deleted = true },
		"merged":            func(r *RecordRow) { r.MergedInto = "another" },
		"private":           func(r *RecordRow) { r.ProtectionLevel = "private" },
		"custom stt":        func(r *RecordRow) { r.CustomSTT = true },
		"newer upload":      func(r *RecordRow) { r.UploadRevision = IntValue(8) },
		"resealed":          func(r *RecordRow) { r.SealedAt = seal() + 1 },
		"upload open":       func(r *RecordRow) { r.UploadSessions = true },
		"partial":           func(r *RecordRow) { r.AudioPartial = true },
		"upload failed":     func(r *RecordRow) { r.UploadFailed = true },
		"finish moved":      func(r *RecordRow) { r.FinishedAt = finishNow.Add(time.Second) },
		"new finalization":  func(r *RecordRow) { r.FinalizationRevision = IntValue(4) },
		"no intent":         func(r *RecordRow) { r.Intent = nil },
		"manual end":        func(r *RecordRow) { r.ManualEnd = true },
		"no transcript":     func(r *RecordRow) { r.ProjectionRevision = 0 },
		"notes written":     func(r *RecordRow) { r.NotesWritten = true },
		"other lane":        func(r *RecordRow) { r.LaneOwner = "" },
		"still processing":  func(r *RecordRow) { r.Status = "processing" },
		"not recording":     func(r *RecordRow) { r.Recording = false },
		"no cloud sync":     func(r *RecordRow) { r.PrivateCloudSync = false },
		"locked":            func(r *RecordRow) { r.Locked = true },
		"discarded":         func(r *RecordRow) { r.Discarded = true },
		"nested id":         func(r *RecordRow) { r.ID = "a/b" },
		"intent job moved":  func(r *RecordRow) { r.FinalizationJobID = "other" },
		"boolean intent":    func(r *RecordRow) { r.Intent.Revision = IntOf(true) },
		"intent unfinished": func(r *RecordRow) { r.Intent.FinishedAt = time.Time{} },
		"no finish time":    func(r *RecordRow) { r.FinishedAt, r.Intent.FinishedAt = time.Time{}, time.Time{} },
	}
	for name, change := range refusals {
		changed := completedRecording()
		change(&changed)
		if _, ok := NewReadyPatch(changed, 7, seal(), finishNow); ok {
			t.Errorf("%s: promoted", name)
		}
	}
	if _, ok := NewReadyPatch(completedRecording(), 6, seal(), finishNow); ok {
		t.Error("a proof for another upload revision bound")
	}
	if _, ok := NewReadyPatch(completedRecording(), 7, seal()+1, finishNow); ok {
		t.Error("a proof for another seal bound")
	}
}

func TestSealBarrierOrder(t *testing.T) {
	row := completedRecording()
	if got := SealBarrier(row); got != SealReady {
		t.Fatal(got)
	}
	cases := []struct {
		want   Barrier
		change func(*RecordRow)
	}{
		{SealAbsent, func(r *RecordRow) { r.LaneOwner, r.Status = "other", "processing" }},
		{SealRecordOpen, func(r *RecordRow) { r.AudioClosed, r.ProjectionRevision = false, 0 }},
		{SealTranscriptPending, func(r *RecordRow) { r.ProjectionRevision, r.NotesWritten = 0, true }},
		{SealNotesWritten, func(r *RecordRow) { r.NotesWritten = true }},
	}
	for _, tc := range cases {
		changed := completedRecording()
		tc.change(&changed)
		if got := SealBarrier(changed); got != tc.want {
			t.Errorf("want %q, got %q", tc.want, got)
		}
	}
}

func finishUnit() (FinishUnit, ProjectionEntry, RecordBinding) {
	capture := 1000.0
	result := json.RawMessage(`{"outcome":"speech","segments":[1,2]}`)
	job := FinishUnit{InputRevision: IntValue(7), SealedAt: seal(), OwnerID: finishOwner,
		PrivacyGeneration: IntValue(2), Result: result, CaptureAt: &capture}
	entry := ProjectionEntry{Result: json.RawMessage(`{"segments":[1.0,2],"outcome":"speech"}`),
		OwnerKey: OwnerKey(finishOwner), SegmentID: "unit", CaptureAt: &capture, ProjectionState: "ready"}
	return job, entry, RecordBinding{OwnerID: finishOwner, PrivacyGeneration: 2}
}

func TestUnitMatchesSameSealOwnerAndParts(t *testing.T) {
	job, entry, binding := finishUnit()
	if !UnitMatches(job, entry, binding, "unit", 7, seal()) {
		t.Fatal("a matching unit was refused")
	}
	entry.ProjectionState = "completed"
	entry.Parts, entry.PartCount = []string{"1", "0"}, IntValue(2)
	if !UnitMatches(job, entry, binding, "unit", 7, seal()) {
		t.Fatal("complete parts were refused")
	}
	other := 1001.0
	refusals := map[string]func(*FinishUnit, *ProjectionEntry){
		"revision":        func(j *FinishUnit, _ *ProjectionEntry) { j.InputRevision = IntValue(6) },
		"seal":            func(j *FinishUnit, _ *ProjectionEntry) { j.SealedAt++ },
		"owner":           func(j *FinishUnit, _ *ProjectionEntry) { j.OwnerID = "other" },
		"generation":      func(j *FinishUnit, _ *ProjectionEntry) { j.PrivacyGeneration = IntValue(3) },
		"no result":       func(j *FinishUnit, e *ProjectionEntry) { j.Result, e.Result = nil, nil },
		"null result":     func(j *FinishUnit, e *ProjectionEntry) { j.Result, e.Result = json.RawMessage("null"), nil },
		"result differs":  func(_ *FinishUnit, e *ProjectionEntry) { e.Result = json.RawMessage(`{"outcome":"silence"}`) },
		"owner key":       func(_ *FinishUnit, e *ProjectionEntry) { e.OwnerKey = OwnerKey("other") },
		"segment":         func(_ *FinishUnit, e *ProjectionEntry) { e.SegmentID = "sibling" },
		"capture":         func(_ *FinishUnit, e *ProjectionEntry) { e.CaptureAt = &other },
		"capture missing": func(_ *FinishUnit, e *ProjectionEntry) { e.CaptureAt = nil },
		"pending":         func(_ *FinishUnit, e *ProjectionEntry) { e.ProjectionState = "pending" },
		"redriven":        func(_ *FinishUnit, e *ProjectionEntry) { e.Redriven = true },
		"parts no count":  func(_ *FinishUnit, e *ProjectionEntry) { e.Parts = []string{"0"} },
		"count no parts":  func(_ *FinishUnit, e *ProjectionEntry) { e.PartCount = IntValue(1) },
		"count zero":      func(_ *FinishUnit, e *ProjectionEntry) { e.PartCount = IntValue(0) },
		"count null parts": func(_ *FinishUnit, e *ProjectionEntry) {
			e.Parts, e.PartCount = []string{"0"}, IntOf(nil)
		},
		"gap in parts": func(_ *FinishUnit, e *ProjectionEntry) { e.Parts, e.PartCount = []string{"0", "2"}, IntValue(2) },
		"short parts":  func(_ *FinishUnit, e *ProjectionEntry) { e.Parts, e.PartCount = []string{"0"}, IntValue(2) },
		"bool count":   func(_ *FinishUnit, e *ProjectionEntry) { e.Parts, e.PartCount = []string{"0"}, IntOf(true) },
	}
	for name, change := range refusals {
		j, e, b := finishUnit()
		change(&j, &e)
		if UnitMatches(j, e, b, "unit", 7, seal()) {
			t.Errorf("%s: matched", name)
		}
	}
	j, e, b := finishUnit()
	j.CaptureAt, e.CaptureAt = nil, nil
	if !UnitMatches(j, e, b, "unit", 7, seal()) {
		t.Error("units without capture clocks on both sides must match")
	}
}

func requestedRecording() RecordRow {
	row := completedRecording()
	row.Intent = nil
	row.FinishRecording, row.ManualEndRequested = true, true
	return row
}

func noWindow(string) (FinishWindow, error) {
	return FinishWindow{}, errors.New("window must not be read")
}

func TestRequestedFinishPromotesWholeRecordProjection(t *testing.T) {
	job := FinishUnit{InputRevision: IntValue(7)}
	got, err := RequestedFinish(requestedRecording(), finishCID, false, job, finishNow, noWindow)
	if err != nil || !got.Promote || got.Empty || got.ClearRequest || !got.PendingSince.Equal(finishNow) {
		t.Fatalf("%+v %v", got, err)
	}
	silent, err := RequestedFinish(requestedRecording(), finishCID, true, job, finishNow, noWindow)
	if err != nil || !silent.Promote || !silent.Empty {
		t.Fatalf("silent recording without a window: %+v %v", silent, err)
	}
	unchanged := map[string]func(*RecordRow, *FinishUnit){
		"explicit stop":     func(r *RecordRow, _ *FinishUnit) { r.Intent = &FinishIntent{} },
		"no pointer":        func(r *RecordRow, _ *FinishUnit) { r.FinishRecording = false },
		"not requested":     func(r *RecordRow, _ *FinishUnit) { r.ManualEndRequested = false },
		"already ended":     func(r *RecordRow, _ *FinishUnit) { r.ManualEnd = true },
		"partial":           func(r *RecordRow, _ *FinishUnit) { r.AudioPartial = true },
		"upload failed":     func(r *RecordRow, _ *FinishUnit) { r.UploadFailed = true },
		"locked":            func(r *RecordRow, _ *FinishUnit) { r.Locked = true },
		"private":           func(r *RecordRow, _ *FinishUnit) { r.ProtectionLevel = "private" },
		"newer upload":      func(r *RecordRow, _ *FinishUnit) { r.UploadRevision = IntValue(8) },
		"legacy mismatch":   func(_ *RecordRow, j *FinishUnit) { *j = FinishUnit{LegacyInputRevision: IntValue(6)} },
		"legacy boolean":    func(_ *RecordRow, j *FinishUnit) { *j = FinishUnit{LegacyInputRevision: IntOf(true)} },
		"deleted":           func(r *RecordRow, _ *FinishUnit) { r.Deleted = true },
		"not recording":     func(r *RecordRow, _ *FinishUnit) { r.Recording = false },
		"processing":        func(r *RecordRow, _ *FinishUnit) { r.Status = "processing" },
		"no finish time":    func(r *RecordRow, _ *FinishUnit) { r.FinishedAt = time.Time{} },
		"discarded":         func(r *RecordRow, _ *FinishUnit) { r.Discarded = true },
		"no projection":     func(r *RecordRow, _ *FinishUnit) { r.ProjectionRevision = 0 },
		"merged no pointer": func(r *RecordRow, _ *FinishUnit) { r.MergedInto, r.FinishRecording, r.FinishWindowID = "s", false, "w" },
	}
	for name, change := range unchanged {
		row, j := requestedRecording(), job
		change(&row, &j)
		got, err := RequestedFinish(row, finishCID, false, j, finishNow, noWindow)
		if err != nil || got.Changed() {
			t.Errorf("%s: %+v %v", name, got, err)
		}
	}
	row := requestedRecording()
	row.MergedInto = "survivor"
	if got, err := RequestedFinish(row, finishCID, false, job, finishNow, noWindow); err != nil || !got.ClearRequest || got.Promote {
		t.Error("a redirected recording withdraws the request without promoting")
	}
	legacy := FinishUnit{LegacyInputRevision: IntValue(7)}
	if got, err := RequestedFinish(requestedRecording(), finishCID, false, legacy, finishNow, noWindow); err != nil || !got.Promote {
		t.Error("a matching legacy revision is the fallback")
	}
	row = requestedRecording()
	row.Discarded = true
	if got, err := RequestedFinish(row, finishCID, true, job, finishNow, noWindow); err != nil || !got.ClearRequest {
		t.Error("a discarded silent recording withdraws the request")
	}
}

func liveWindow() FinishWindow {
	return FinishWindow{StartedAt: finishNow.Add(-time.Hour), FinishedAt: finishNow.Add(-time.Minute),
		Status: "in_progress", TileState: "live", Derived: true, RecordingIDs: []string{finishCID}}
}

func TestRequestedFinishSilentWindow(t *testing.T) {
	job := FinishUnit{InputRevision: IntValue(7)}
	row := requestedRecording()
	row.FinishRecording, row.FinishWindowID = false, "window"
	read := 0
	window := func(w FinishWindow) func(string) (FinishWindow, error) {
		return func(id string) (FinishWindow, error) {
			read++
			if id != "window" {
				t.Fatalf("read %q", id)
			}
			return w, nil
		}
	}
	got, err := RequestedFinish(row, finishCID, true, job, finishNow, window(liveWindow()))
	if err != nil || !got.Promote || !got.Empty || read != 1 {
		t.Fatalf("%+v %v %d", got, err, read)
	}
	for name, change := range map[string]func(*FinishWindow){
		"closed":       func(w *FinishWindow) { w.Status = "completed" },
		"not live":     func(w *FinishWindow) { w.TileState = "writing" },
		"legacy":       func(w *FinishWindow) { w.Derived = false },
		"recording":    func(w *FinishWindow) { w.Recording = true },
		"hidden":       func(w *FinishWindow) { w.HomeHidden = true },
		"deleted":      func(w *FinishWindow) { w.Deleted = true },
		"discarded":    func(w *FinishWindow) { w.Discarded = true },
		"stale":        func(w *FinishWindow) { w.FinishedAt = finishNow.Add(-3 * time.Hour) },
		"no clock":     func(w *FinishWindow) { w.FinishedAt, w.StartedAt = time.Time{}, time.Time{} },
		"locked":       func(w *FinishWindow) { w.Locked = true },
		"later window": func(w *FinishWindow) { w.FinishedAt = finishNow.Add(time.Second) },
		"other member": func(w *FinishWindow) { w.RecordingIDs = []string{"other"} },
	} {
		w := liveWindow()
		change(&w)
		got, err := RequestedFinish(row, finishCID, true, job, finishNow, window(w))
		if err != nil || !got.ClearRequest || got.Promote {
			t.Errorf("%s: %+v %v", name, got, err)
		}
	}
	started := liveWindow()
	started.FinishedAt = time.Time{}
	if got, err := RequestedFinish(row, finishCID, true, job, finishNow, window(started)); err != nil || !got.Promote {
		t.Error("a window without an end uses its start for activity")
	}
	discarded := row
	discarded.Discarded = true
	if got, err := RequestedFinish(discarded, finishCID, true, job, finishNow, window(liveWindow())); err != nil || !got.ClearRequest {
		t.Error("a discarded recording withdraws the request")
	}
	boom := errors.New("read failed")
	if _, err := RequestedFinish(row, finishCID, true, job, finishNow, func(string) (FinishWindow, error) {
		return FinishWindow{}, boom
	}); !errors.Is(err, boom) {
		t.Errorf("window read error %v", err)
	}
	if got, err := RequestedFinish(row, finishCID, false, job, finishNow, noWindow); err != nil || !got.Promote || got.Empty {
		t.Error("a spoken recording is promoted without reading the window")
	}
}

func TestFieldClassification(t *testing.T) {
	if IntOf(nil).Kind != IntNull || IntOf(int64(3)) != IntValue(3) || IntOf(true).Kind != IntOther ||
		IntOf(3.0).Kind != IntOther || !IntOf(nil).Missing() || !(Int{}).Missing() || IntOf("3").Is(3) {
		t.Fatal("integer fields must keep Python's type distinctions")
	}
	if FloatOf(true) != 0 || FloatOf(int64(2)) != 2 || FloatOf(2.5) != 2.5 || FloatOf("2") != 0 {
		t.Fatal("seal clocks must be numbers")
	}
	for _, v := range []any{nil, false, "", int64(0), 0.0, map[string]any{}, []any{}} {
		if Truthy(v) {
			t.Errorf("%#v is falsy", v)
		}
	}
	for _, v := range []any{true, "x", int64(1), 0.5, map[string]any{"pending": true}, []any{1}, finishNow} {
		if !Truthy(v) {
			t.Errorf("%#v is truthy", v)
		}
	}
}
