package docstore

import (
	"context"
	"encoding/json"
	"errors"
	"math"
	"os"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"

	pb "cloud.google.com/go/firestore/apiv1/firestorepb"
	"google.golang.org/protobuf/types/known/timestamppb"
)

type deletedTimeSpan struct {
	Start *float64 `json:"start"`
	End   float64  `json:"end"`
}

func deletedTimeStamp(seconds float64) *pb.Value {
	return &pb.Value{ValueType: &pb.Value_TimestampValue{TimestampValue: timestamppb.New(captureInstant(seconds))}}
}

func deletedTimeRowsOf(spans []deletedTimeSpan) *pb.Value {
	rows := &pb.ArrayValue{}
	for _, span := range spans {
		start := &pb.Value{ValueType: &pb.Value_NullValue{}}
		if span.Start != nil {
			start = deletedTimeStamp(*span.Start)
		}
		rows.Values = append(rows.Values, &pb.Value{ValueType: &pb.Value_MapValue{MapValue: &pb.MapValue{
			Fields: map[string]*pb.Value{"start": start, "end": deletedTimeStamp(span.End)}}}})
	}
	return &pb.Value{ValueType: &pb.Value_ArrayValue{ArrayValue: rows}}
}

func deletedTimeDoc(spans, passes []deletedTimeSpan, lifted ...deletedTimeSpan) *pb.Document {
	return &pb.Document{Fields: map[string]*pb.Value{
		"version": {ValueType: &pb.Value_IntegerValue{IntegerValue: 1}},
		"spans":   deletedTimeRowsOf(spans), "passes": deletedTimeRowsOf(passes), "lifted": deletedTimeRowsOf(lifted),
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
		Passes  []deletedTimeSpan `json:"passes"`
		Lifted  []deletedTimeSpan `json:"lifted"`
		Start   *float64          `json:"start"`
		Seconds float64           `json:"seconds"`
		Trusted bool              `json:"trusted"`
		Item    bool              `json:"item"`
	}
	if err = json.Unmarshal(raw, &cases); err != nil || len(cases) < 36 {
		t.Fatalf("%d cases, %v", len(cases), err)
	}
	for _, c := range cases {
		t.Run(c.Name, func(t *testing.T) {
			doc, binding := deletedTimeDoc(c.Spans, c.Passes, c.Lifted...), DeletionBinding{Key: "k", Untrusted: !c.Trusted}
			if c.Item {
				doc.Fields["items"] = deletedTimeItems(&pb.Value{ValueType: &pb.Value_StringValue{StringValue: heldRow(binding)}})
			}
			account, err := parseDeletedTime(doc)
			if err != nil {
				t.Fatal(err)
			}
			if c.Start != nil {
				binding.Start, binding.End = *c.Start, *c.Start+c.Seconds
			}
			if got := account.holds(binding); got != (c.Verdict == "hold") {
				t.Fatalf("holds: %v", got)
			}
		})
	}
}

func deletedTimeItems(items ...*pb.Value) *pb.Value {
	list := &pb.ArrayValue{}
	for _, item := range items {
		fields := map[string]*pb.Value{}
		if item != nil {
			fields["item"] = item
		}
		list.Values = append(list.Values, &pb.Value{ValueType: &pb.Value_MapValue{MapValue: &pb.MapValue{Fields: fields}}})
	}
	return &pb.Value{ValueType: &pb.Value_ArrayValue{ArrayValue: list}}
}

func TestDeletedTimeBoundsThatAreNoTime(t *testing.T) {
	account, err := parseDeletedTime(deletedTimeDoc([]deletedTimeSpan{{End: 1000}}, []deletedTimeSpan{{End: 2000}}))
	if err != nil {
		t.Fatal(err)
	}
	for _, b := range []DeletionBinding{{}, {Start: math.NaN(), End: 5000}, {Start: 4000, End: math.NaN()}, {Start: 4000, End: math.Inf(1)}, {Start: math.Inf(-1), End: 5000}, {Start: 5000, End: 4000}} {
		if !account.holds(b) {
			t.Errorf("%v went on", b)
		}
	}
}

func TestDamagedDeletedTimeIsNotNothing(t *testing.T) {
	if account, err := parseDeletedTime(nil); err != nil || len(account.spans) != 0 {
		t.Fatalf("no document: %v %v", account, err)
	}
	row := func(doc *pb.Document) map[string]*pb.Value {
		return doc.Fields["spans"].GetArrayValue().Values[0].GetMapValue().Fields
	}
	words := &pb.Value{ValueType: &pb.Value_StringValue{StringValue: "2026-12-26T11:59:00Z"}}
	start := 2000.0
	for name, damage := range map[string]func(*pb.Document){
		"no version":             func(d *pb.Document) { delete(d.Fields, "version") },
		"items that are no list": func(d *pb.Document) { d.Fields["items"] = words },
		"item without a name":    func(d *pb.Document) { d.Fields["items"] = deletedTimeItems(nil) },
		"item that is no word":   func(d *pb.Document) { d.Fields["items"] = deletedTimeItems(d.Fields["version"]) },
		"another version": func(d *pb.Document) {
			d.Fields["version"] = &pb.Value{ValueType: &pb.Value_IntegerValue{IntegerValue: 2}}
		},
		"version 1.0": func(d *pb.Document) {
			d.Fields["version"] = &pb.Value{ValueType: &pb.Value_DoubleValue{DoubleValue: 1}}
		},
		"version true": func(d *pb.Document) {
			d.Fields["version"] = &pb.Value{ValueType: &pb.Value_BooleanValue{BooleanValue: true}}
		},
		"no spans":        func(d *pb.Document) { delete(d.Fields, "spans") },
		"no start stored": func(d *pb.Document) { delete(row(d), "start") },
		"no end":          func(d *pb.Document) { delete(row(d), "end") },
		"a date in words": func(d *pb.Document) { row(d)["end"] = words },
		"start in words":  func(d *pb.Document) { row(d)["start"] = words },
		"turned around":   func(d *pb.Document) { row(d)["start"] = deletedTimeStamp(start) },
		"damaged pass":    func(d *pb.Document) { d.Fields["passes"] = words },
		"damaged lift":    func(d *pb.Document) { d.Fields["lifted"] = words },
	} {
		doc := deletedTimeDoc([]deletedTimeSpan{{End: 1000}}, nil)
		damage(doc)
		if _, err := parseDeletedTime(doc); !errors.Is(err, ErrSpanUnknown) {
			t.Errorf("%s: %v", name, err)
		}
	}
}

func TestParseDeletedTime(t *testing.T) {
	for raw, want := range map[string]bool{"": false, "off": false, "on": true} {
		if got, err := ParseDeletedTime(raw); got != want || err != nil {
			t.Errorf("%q: %v, %v", raw, got, err)
		}
	}
	// Python refuses the same words (test_deleted_time.py).
	for _, raw := range []string{"count", "ON", " on ", "OFF", "onn", "true", "1", "yes"} {
		if got, err := ParseDeletedTime(raw); got || !errors.Is(err, ErrDeletedTimeMode) {
			t.Errorf("%q: %v, %v", raw, got, err)
		}
	}
}

// movingClock is a clock the test moves.
type movingClock struct{ at time.Time }

func (c *movingClock) Now() time.Time                       { return c.at }
func (c *movingClock) After(time.Duration) <-chan time.Time { return nil }

// The list answers from memory through two failed renewals. Then one account is looked up, with an alarm as that starts.
func TestDeletedTimesInMemory(t *testing.T) {
	var alarms, verdicts []string
	var listErr, readErr error
	rows := 0
	reads, now := 0, &movingClock{time.Unix(1_800_000_000, 0)}
	old := deletedTimeDoc([]deletedTimeSpan{{End: 1_790_000_000}}, nil)
	d := &deletedTimes{
		list: func(context.Context) (map[string]*pb.Document, error) {
			return map[string]*pb.Document{"with": old, "damaged": {}}, listErr
		},
		read: func(context.Context, string) (*pb.Document, error) { reads++; return nil, readErr },
		hold: func(_ context.Context, _ string, held []DeletionBinding, _ time.Time) error {
			rows += len(held)
			return nil
		},
		clock: now,
		events: DeletedTimeEvents{
			Judged: func(verdict string) { verdicts = append(verdicts, verdict) },
			Alarm:  func(kind string, _ error) { alarms = append(alarms, kind) },
		},
	}
	send := []DeletionBinding{{Start: 1_780_000_000, End: 1_780_000_060, Send: true}}
	fresh := []DeletionBinding{{Start: 1_799_000_000, End: 1_799_000_060, Send: true}}
	check := func(uid string, chunks []DeletionBinding, want error) {
		t.Helper()
		if err := d.check(t.Context(), uid, chunks); !errors.Is(err, want) || (err == nil) != (want == nil) {
			t.Fatalf("%s: got %v, want %v", uid, err, want)
		}
	}
	if !d.refresh(t.Context(), time.Second) {
		t.Fatal("no list")
	}
	check("with", send, ErrSpanOverlap)
	check("with", slices.Concat(fresh, send), ErrSpanOverlap)
	check("with", fresh, nil)
	check("without", send, nil)
	check("damaged", fresh, ErrSpanUnknown)
	check("with", []DeletionBinding{{Start: 1_780_000_000, End: 1_780_000_060}}, nil) // an upload receipt sends nothing
	if !slices.Equal(verdicts, []string{"hold", "hold", "keep", "unreadable"}) || reads != 0 {
		t.Fatalf("%v, %d reads", verdicts, reads)
	}
	if deletedTimeLease != 150*time.Second { // Python's test names the same number
		t.Fatalf("lease %v", deletedTimeLease)
	}
	listErr = errors.New("down")
	now.at = now.at.Add(deletedTimeLease)
	if d.refresh(t.Context(), time.Second) {
		t.Fatal("a failed list counts")
	}
	check("with", send, ErrSpanOverlap)
	now.at = now.at.Add(time.Second)
	check("without", send, nil)
	readErr = errors.New("down")
	check("without", send, ErrSpanUnknown)
	reader := &DeletionReader{times: d}
	if !slices.Contains(reader.DeletedTimeOwners(), "without") {
		t.Fatal("unreadable owner's copy unprotected")
	}
	check("with", send, ErrSpanUnknown)
	if !slices.Equal(alarms, []string{"refresh_failed", "direct_lookup"}) {
		t.Fatalf("unexpected default fallback: %v", alarms)
	}
	d.allowOldList = true
	report := d.events.Alarm
	d.events.Alarm = nil
	check("without", send, ErrSpanUnknown)
	d.events.Alarm = report
	for range 2 {
		check("without", send, nil)
		check("with", send, ErrSpanOverlap)
		check("damaged", fresh, ErrSpanUnknown)
	}
	d.refresh(t.Context(), time.Second)
	check("without", send, nil)
	if !slices.Equal(alarms, []string{"refresh_failed", "direct_lookup", "old_list", "refresh_failed", "old_list"}) {
		t.Fatalf("%v", alarms)
	}
	// Only for half an hour from the last list on. Python's test names the same number.
	now.at = now.at.Add(30*time.Minute - deletedTimeLease - time.Second)
	check("without", send, nil)
	now.at = now.at.Add(time.Second)
	check("without", send, ErrSpanUnknown)
	check("with", send, ErrSpanUnknown)
	never := &deletedTimes{allowOldList: true, list: d.list, read: d.read, clock: now, events: d.events}
	never.refresh(t.Context(), time.Second)
	if err := never.check(t.Context(), "without", send); !errors.Is(err, ErrSpanUnknown) {
		t.Fatalf("a process that never had a list guesses: %v", err)
	}
	reads, listErr = 0, nil
	d.refresh(t.Context(), time.Second)
	check("without", send, nil)
	if slices.Contains(reader.DeletedTimeOwners(), "without") {
		t.Fatal("direct lookup outlived a full refresh")
	}
	if rows != 1 { // one piece, however often it is asked about
		t.Fatalf("%d rows", rows)
	}
	if reads != 0 {
		t.Fatal("a fresh list still looks accounts up")
	}
	var off *deletedTimes
	if err := off.check(t.Context(), "with", send); err != nil {
		t.Fatal(err)
	}
}

// Support must be able to find what waits. Without its row the caller hears "unknown" and asks again soon.
func TestDeletedTimeListsWhatWaits(t *testing.T) {
	var alarms, written []string
	var down error
	now := &movingClock{time.Unix(1_800_000_000, 0)}
	d := &deletedTimes{
		list: func(context.Context) (map[string]*pb.Document, error) {
			return map[string]*pb.Document{"with": deletedTimeDoc([]deletedTimeSpan{{End: 1_790_000_000}}, nil), "lifted": deletedTimeDoc(nil, nil, deletedTimeSpan{End: 1_790_000_000})}, nil
		},
		hold: func(ctx context.Context, uid string, held []DeletionBinding, _ time.Time) error {
			if deadline, ok := ctx.Deadline(); !ok || time.Until(deadline) < deletedTimeAccount/2 {
				t.Error("the caller's short limit cuts the write off")
			}
			for _, b := range held {
				if down == nil {
					written = append(written, uid+"/"+b.Key)
				}
			}
			return down
		},
		clock:  now,
		events: DeletedTimeEvents{Alarm: func(kind string, _ error) { alarms = append(alarms, kind) }},
	}
	d.refresh(t.Context(), time.Second)
	old := func(key string) DeletionBinding {
		return DeletionBinding{Key: key, Start: 1_780_000_000, End: 1_780_000_060}
	}
	fresh := DeletionBinding{Key: "new", Start: 1_799_000_000, End: 1_799_000_060}
	ask := func(uid string, chunks ...DeletionBinding) ([]bool, error) {
		short, stop := context.WithTimeout(t.Context(), time.Millisecond)
		defer stop()
		return d.waiting(short, uid, chunks)
	}
	for _, uid := range []string{"somebody", "lifted"} {
		if waits, err := ask(uid, old("a")); waits != nil || err != nil {
			t.Fatalf("%s: %v %v", uid, waits, err)
		}
	}
	down = errors.New("down")
	if waits, err := ask("with", old("a"), fresh); waits != nil || !errors.Is(err, ErrSpanUnknown) {
		t.Fatalf("not listed: %v %v", waits, err)
	}
	down = nil
	for range 3 {
		if waits, err := ask("with", old("a"), fresh, old("b")); err != nil || !slices.Equal(waits, []bool{true, false, true}) {
			t.Fatalf("listed: %v %v", waits, err)
		}
	}
	if !slices.Equal(written, []string{"with/a", "with/b"}) || !slices.Equal(alarms, []string{"not_listed"}) {
		t.Fatalf("%v, %v", written, alarms)
	}
	now.at = now.at.Add(time.Minute)
	d.refresh(t.Context(), time.Second)
	now.at = now.at.Add(deletedTimeNoted)
	d.refresh(t.Context(), time.Second)
	if _, err := ask("with", old("a")); err != nil || len(written) != 3 {
		t.Fatalf("an hour later: %v, %v", written, err)
	}
}

func TestDeletedTimeSaysWhenNoDateIsSure(t *testing.T) {
	for want, pieces := range map[string][]DeletionBinding{
		"deleted_time": {{Start: 10, End: 70}},
		"no_sure_date": {{Start: 10, End: 70, Untrusted: true}, {End: 60}, {Start: -5, End: 60}, {Start: 10, End: 10}, {Start: math.NaN(), End: 60}},
	} {
		for _, b := range pieces {
			if got := heldReason(b); got != want {
				t.Errorf("%+v: %s", b, got)
			}
		}
	}
}

func TestDeletedTimeWatcherStartsStrict(t *testing.T) {
	host := os.Getenv("FIRESTORE_EMULATOR_HOST")
	if host == "" {
		t.Skip("requires Firestore emulator")
	}
	r, err := OpenDeletionReader(t.Context(), Config{Project: "demo-cutoff-default", Emulator: host})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := r.Close(); err != nil {
			t.Error(err)
		}
	})
	r.WatchDeletedTime(t.Context(), clock.System{}, DeletedTimeEvents{})
	if r.times.allowOldList {
		t.Fatal("watcher enabled stale reads")
	}
}
