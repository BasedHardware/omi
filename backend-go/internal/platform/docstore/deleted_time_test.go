package docstore

import (
	"encoding/json"
	"errors"
	"os"
	"testing"
	"time"

	pb "cloud.google.com/go/firestore/apiv1/firestorepb"
	"google.golang.org/protobuf/types/known/timestamppb"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

type deletedTimeSpan struct {
	Start *float64 `json:"start"`
	End   float64  `json:"end"`
	SetAt float64  `json:"set_at"`
}

func stamp(seconds float64) *pb.Value {
	return &pb.Value{ValueType: &pb.Value_TimestampValue{TimestampValue: timestamppb.New(captureInstant(seconds))}}
}

func deletedTimeDoc(version int64, spans ...deletedTimeSpan) *pb.Document {
	rows := &pb.ArrayValue{}
	for _, span := range spans {
		start := &pb.Value{ValueType: &pb.Value_NullValue{}}
		if span.Start != nil {
			start = stamp(*span.Start)
		}
		rows.Values = append(rows.Values, &pb.Value{ValueType: &pb.Value_MapValue{MapValue: &pb.MapValue{
			Fields: map[string]*pb.Value{"start": start, "end": stamp(span.End), "set_at": stamp(span.SetAt)}}}})
	}
	return &pb.Document{Fields: map[string]*pb.Value{
		"version": {ValueType: &pb.Value_IntegerValue{IntegerValue: version}},
		"spans":   {ValueType: &pb.Value_ArrayValue{ArrayValue: rows}},
	}}
}

// The same cases run against Python (backend/tests/unit/test_deleted_time.py).
func TestDeletedTimeCases(t *testing.T) {
	raw, err := os.ReadFile("../../../../backend/tests/fixtures/deleted_time_cases.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases []struct {
		Name    string            `json:"name"`
		Verdict string            `json:"verdict"`
		Spans   []deletedTimeSpan `json:"spans"`
		Start   *float64          `json:"start"`
		Seconds float64           `json:"seconds"`
		Now     float64           `json:"now"`
		Trusted bool              `json:"trusted"`
	}
	if err = json.Unmarshal(raw, &cases); err != nil || len(cases) < 20 {
		t.Fatalf("%d cases, %v", len(cases), err)
	}
	for _, c := range cases {
		t.Run(c.Name, func(t *testing.T) {
			spans, err := parseDeletedTime(deletedTimeDoc(1, c.Spans...), captureInstant(c.Now))
			if err != nil {
				t.Fatal(err)
			}
			binding := DeletionBinding{Untrusted: !c.Trusted}
			if c.Start != nil {
				binding.Start, binding.End = *c.Start, *c.Start+c.Seconds
			}
			want := DeletedTimeHold
			if c.Verdict == "keep" {
				want = DeletedTimeKeep
			}
			if got := judgeDeletedTime(spans, binding, captureInstant(c.Now)); got != want {
				t.Fatalf("got %s, want %s", got, want)
			}
		})
	}
}

func TestOutsideDeletedTime(t *testing.T) {
	at := time.Date(2026, 12, 26, 12, 0, 0, 0, time.UTC)
	now := float64(at.Unix())
	everything := deletedTimeDoc(1, deletedTimeSpan{End: now - 60, SetAt: now - 60})
	old := DeletionBinding{Start: now - 7200, End: now - 7140}
	fresh := DeletionBinding{Start: now - 30, End: now - 10}
	future := deletedTimeDoc(1, deletedTimeSpan{End: now, SetAt: now - 60})
	damaged := func(change func(map[string]*pb.Value)) *pb.Document {
		doc := deletedTimeDoc(1, deletedTimeSpan{End: now - 60, SetAt: now - 60})
		change(doc.Fields["spans"].GetArrayValue().Values[0].GetMapValue().Fields)
		return doc
	}
	noStart := damaged(func(span map[string]*pb.Value) { delete(span, "start") })
	words := damaged(func(span map[string]*pb.Value) {
		span["end"] = &pb.Value{ValueType: &pb.Value_StringValue{StringValue: "2026-12-26T11:59:00Z"}}
	})
	for name, test := range map[string]struct {
		mode   DeletedTimeMode
		doc    *pb.Document
		chunks []DeletionBinding
		err    error
		judged DeletedTimeVerdict
	}{
		"no document":       {DeletedTimeOn, nil, []DeletionBinding{old}, nil, ""},
		"taken back":        {DeletedTimeOn, deletedTimeDoc(1), []DeletionBinding{old}, nil, ""},
		"old sound waits":   {DeletedTimeOn, everything, []DeletionBinding{old}, ErrSpanOverlap, DeletedTimeHold},
		"new sound goes":    {DeletedTimeOn, everything, []DeletionBinding{fresh}, nil, DeletedTimeKeep},
		"one old chunk":     {DeletedTimeOn, everything, []DeletionBinding{fresh, old}, ErrSpanOverlap, DeletedTimeHold},
		"unknown shape":     {DeletedTimeOn, deletedTimeDoc(2), []DeletionBinding{fresh}, ErrSpanUnknown, DeletedTimeUnreadable},
		"after it was set":  {DeletedTimeOn, future, []DeletionBinding{fresh}, ErrSpanUnknown, DeletedTimeUnreadable},
		"set in the future": {DeletedTimeOn, deletedTimeDoc(1, deletedTimeSpan{End: now, SetAt: now + 301}), []DeletionBinding{fresh}, ErrSpanUnknown, DeletedTimeUnreadable},
		"no start stored":   {DeletedTimeOn, noStart, []DeletionBinding{fresh}, ErrSpanUnknown, DeletedTimeUnreadable},
		"a date in words":   {DeletedTimeOn, words, []DeletionBinding{fresh}, ErrSpanUnknown, DeletedTimeUnreadable},
	} {
		t.Run(name, func(t *testing.T) {
			var judged DeletedTimeVerdict
			reader := &DeletionReader{Time: test.mode, Clock: clock.Fixed{T: at}, Judged: func(mode DeletedTimeMode, verdict DeletedTimeVerdict) {
				if mode != test.mode {
					t.Errorf("mode %s", mode)
				}
				judged = verdict
			}}
			if err := reader.outsideDeletedTime(test.doc, test.chunks); !errors.Is(err, test.err) || (err == nil) != (test.err == nil) {
				t.Fatalf("got %v, want %v", err, test.err)
			}
			if judged != test.judged {
				t.Fatalf("judged %q, want %q", judged, test.judged)
			}
		})
	}
}

func TestDeletedTimeMode(t *testing.T) {
	for raw, want := range map[string]DeletedTimeMode{"": DeletedTimeOff, "off": DeletedTimeOff, "count": DeletedTimeCount, "on": DeletedTimeOn} {
		if got, err := ParseDeletedTimeMode(raw); got != want || err != nil {
			t.Errorf("%q: %s, %v", raw, got, err)
		}
	}
	if got, err := ParseDeletedTimeMode("true"); got != DeletedTimeOff || err == nil {
		t.Errorf("unknown setting: %s, %v", got, err)
	}
	if (&DeletionReader{}).holdsTime([]DeletionBinding{{Send: true}}) {
		t.Error("an unset reader reads the time")
	}
}
