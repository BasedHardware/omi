package transcribehttpstore

import (
	"errors"
	"math"
	"slices"
	"testing"
)

func TestRetractBase(t *testing.T) {
	src := record{"conversation_id": "old", "segment_ids": []any{"s"}}
	base := record{"source": src, "samples": []any{"old", "shared"}, "embedding": []any{1., 1.}}
	entry := record{"sample_path": "shared", "source": record{"conversation_id": "new"}, "embedding": []any{3., 0.}, "transcript": "new"}
	data := record{baseKey: base, poolKey: []any{entry}, samplesKey: []any{"old", "shared"}}
	changed, paths := retract(data, "old", teachingIDs(data, "old"))
	if !slices.Equal(paths, []string{"old"}) || len(fields(changed[baseKey])) != 0 || fields(changed[sourceKey])["conversation_id"] != "new" {
		t.Fatal(changed, paths)
	}
}

func TestEmbeddingPool(t *testing.T) {
	got := centroid([]any{nil, []any{0., 0.}, []any{math.NaN()}, []any{100., 0.}, []any{int64(0), int64(1)}})
	if len(got) != 2 || got[0] != got[1] || math.Abs(float64(got[0])-math.Sqrt(.5)) > 1e-6 {
		t.Fatal(got)
	}
}

func TestCacheCommands(t *testing.T) {
	var args []string
	s := Store[string]{Owner: "u", URLNamespace: "bucket",
		Get:     func(string) (string, bool, error) { return "malformed", true, nil },
		Command: func(a ...string) error { args = a; return errors.New("unavailable") }}
	if s.Duration() != 0 {
		t.Fatal("bad duration")
	}
	s.SaveDuration(12)
	if !slices.Equal(args, []string{"SET", "users:u:speech_profile_duration", "12.0"}) {
		t.Fatal(args)
	}
	if err := s.SaveURL("u/p", "url"); err == nil {
		t.Fatal("unexpected command error lost")
	}
	if !slices.Equal(args, []string{"SET", "urls:bucket/u/p", "url", "EX", "3599"}) {
		t.Fatal(args)
	}
	if _, err := s.URL("v/p"); err == nil {
		t.Fatal("foreign key")
	}
}

func TestNewTeachingSurvives(t *testing.T) {
	data := record{sourceKey: record{"conversation_id": "m", "segment_ids": []any{"old"}}}
	ids := teachingIDs(data, "m")
	data[sourceKey] = record{"conversation_id": "m", "segment_ids": []any{"new"}}
	if update, paths := retract(data, "m", ids); update != nil || len(paths) != 0 {
		t.Fatal(update, paths)
	}
}
