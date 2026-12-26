package docstore

import (
	"errors"
	"testing"
	"time"

	pb "cloud.google.com/go/firestore/apiv1/firestorepb"
	"google.golang.org/protobuf/types/known/timestamppb"
)

func TestDeletedSpanCoverage(t *testing.T) {
	const start, end = 1800000000.123456, 1800000010.123456
	at := func(micros int64) *pb.Value {
		when := time.UnixMicro(1800000000123456 + micros)
		return &pb.Value{ValueType: &pb.Value_TimestampValue{TimestampValue: timestamppb.New(when)}}
	}
	text := func(v *pb.Value) *pb.Value {
		return &pb.Value{ValueType: &pb.Value_StringValue{StringValue: v.GetTimestampValue().AsTime().Format(time.RFC3339Nano)}}
	}
	cut := func(from, to *pb.Value) *pb.Value {
		return &pb.Value{ValueType: &pb.Value_MapValue{MapValue: &pb.MapValue{Fields: map[string]*pb.Value{"start": from, "end": to}}}}
	}
	list := func(rows ...*pb.Value) *pb.Value {
		return &pb.Value{ValueType: &pb.Value_ArrayValue{ArrayValue: &pb.ArrayValue{Values: rows}}}
	}
	const whole = 10_000_000
	null := &pb.Value{ValueType: &pb.Value_NullValue{}}
	for name, test := range map[string]struct {
		spans     []*pb.Value
		untrusted bool
		gone      bool
		err       error
	}{
		"none":                 {},
		"empty":                {spans: []*pb.Value{list()}, untrusted: true},
		"null":                 {spans: []*pb.Value{null}},
		"exact":                {spans: []*pb.Value{list(cut(at(0), at(whole)))}, gone: true},
		"text bounds":          {spans: []*pb.Value{list(cut(text(at(0)), text(at(whole))))}, gone: true},
		"touches both ends":    {spans: []*pb.Value{list(cut(at(-5), at(0)), cut(at(whole), at(whole+5)))}},
		"one microsecond in":   {spans: []*pb.Value{list(cut(at(-5), at(1)))}, err: ErrSpanOverlap},
		"one microsecond left": {spans: []*pb.Value{list(cut(at(0), at(whole-1)))}, err: ErrSpanOverlap},
		"hole between cuts":    {spans: []*pb.Value{list(cut(at(0), at(400)), cut(at(401), at(whole)))}, err: ErrSpanOverlap},
		"joined across cards":  {spans: []*pb.Value{list(cut(at(300), at(whole))), list(cut(at(-9), at(300)))}, gone: true},
		"nested cuts":          {spans: []*pb.Value{list(cut(at(0), at(whole)), cut(at(5), at(6)))}, gone: true},
		"instant elsewhere":    {spans: []*pb.Value{list(cut(at(-7), at(-7)))}},
		"instant inside":       {spans: []*pb.Value{list(cut(at(7), at(7)))}, err: ErrSpanOverlap},
		"reversed":             {spans: []*pb.Value{list(cut(at(9), at(3)))}, err: ErrSpanUnknown},
		"no end":               {spans: []*pb.Value{list(cut(at(0), nil))}, err: ErrSpanUnknown},
		"not a list":           {spans: []*pb.Value{at(0)}, err: ErrSpanUnknown},
		"untrusted clock":      {spans: []*pb.Value{list(cut(at(0), at(whole)))}, untrusted: true, err: ErrSpanUnknown},
	} {
		t.Run(name, func(t *testing.T) {
			b := DeletionBinding{Start: start, End: end, Untrusted: test.untrusted, spans: test.spans}
			gone, err := b.covered()
			if gone != test.gone || !errors.Is(err, test.err) {
				t.Fatalf("covered = %t, %v", gone, err)
			}
		})
	}
}
