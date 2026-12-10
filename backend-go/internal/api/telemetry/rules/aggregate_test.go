package rules

import (
	"encoding/json"
	"strconv"
	"testing"
)

func str(v any) string {
	s, _ := v.(string)
	return s
}

func num(v any) int64 {
	n, _ := v.(json.Number)
	out, _ := strconv.ParseInt(n.String(), 10, 64)
	return out
}

// TestProjectQueryMatchesThePythonContract replays testdata/aggregates.json, produced by
// merge_day_for_query and project_query: sealed runs, gaps, staleness, channel filters, a
// seeded and an unseeded roster, and a pre-sharding day document.
func TestProjectQueryMatchesThePythonContract(t *testing.T) {
	t.Parallel()
	var vectors struct {
		Now    string                    `json:"now"`
		Shards map[string]map[string]any `json:"shards"`
		Cases  []struct {
			Name    string                    `json:"name"`
			Days    int                       `json:"days"`
			Channel string                    `json:"channel"`
			Roster  map[string]string         `json:"roster"`
			DayDocs map[string]map[string]any `json:"day_docs"`
			Expect  any                       `json:"expect"`
		} `json:"cases"`
	}
	loadVectors(t, "aggregates.json", &vectors)
	now := mustTime(t, vectors.Now)
	shards := map[string]*Shard{}
	for id, doc := range vectors.Shards {
		shards[id] = &Shard{Day: str(doc["day"]), ShardID: id, Series: seriesFromDoc(doc["series"]), Voice: voiceFromDoc(doc["voice"])}
	}
	if len(vectors.Cases) < 11 {
		t.Fatalf("only %d cases: the corpus was truncated", len(vectors.Cases))
	}
	for _, tc := range vectors.Cases {
		t.Run(tc.Name, func(t *testing.T) {
			t.Parallel()
			loaded := map[string]QueryDay{}
			for day, doc := range tc.DayDocs {
				summary := DayFromDoc(doc)
				own := map[string]*Shard{}
				for id := range summary.Shards {
					if shard, ok := shards[id]; ok {
						own[id] = shard
					}
				}
				loaded[day] = QueryDayOf(summary, own)
			}
			roster := Roster{Seeded: tc.Roster != nil, ChannelOf: tc.Roster}
			got, fail := ProjectQuery(loaded, now, tc.Days, tc.Channel, roster)
			if fail != nil {
				t.Fatalf("refused: %s", fail.Message)
			}
			if g, w := CanonicalJSON(AggregatesDoc(got)), CanonicalJSON(tc.Expect); g != w {
				t.Fatalf("feed differs\n got %s\nwant %s", g, w)
			}
		})
	}
}

func TestVoiceActorsAreTheDistinctActorsOfTheChannel(t *testing.T) {
	t.Parallel()
	days := map[string]QueryDay{"2026-12-09": {Voice: map[string]*VoiceRow{
		"a": {ActorID: "uid-test-b", Channel: "production"},
		"b": {ActorID: "uid-test-a", Channel: "beta"},
		"c": {ActorID: "uid-test-b", Channel: "production"},
	}}}
	if got := VoiceActors(days, "all"); len(got) != 2 || got[0] != "uid-test-a" || got[1] != "uid-test-b" {
		t.Fatalf("all: %v", got)
	}
	if got := VoiceActors(days, "beta"); len(got) != 1 || got[0] != "uid-test-a" {
		t.Fatalf("beta: %v", got)
	}
}

func TestProjectQueryRefusesAnUnknownChannelAndWindow(t *testing.T) {
	t.Parallel()
	now := mustTime(t, "2026-12-10T12:00:00Z")
	if _, fail := ProjectQuery(nil, now, 3, "staging", Roster{}); fail == nil || fail.Message != "channel must be production, beta, or all" {
		t.Fatalf("channel: %+v", fail)
	}
	if _, fail := ProjectQuery(nil, now, 91, "all", Roster{}); fail == nil || fail.Message != "days must be between 1 and 90" {
		t.Fatalf("days: %+v", fail)
	}
}
