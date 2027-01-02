package disclosure

import (
	"encoding/json"
	"errors"
	"fmt"
	"maps"
	"os"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
)

type mergeCase struct {
	Name      string         `json:"name"`
	Deleted   string         `json:"deleted"`
	Cut       string         `json:"cut"`
	Reverse   bool           `json:"reverse"`
	Nested    bool           `json:"nested"`
	Hold      bool           `json:"hold"`
	Origins   int            `json:"origins"`
	Leaves    int            `json:"leaves"`
	Ordinary  []float64      `json:"ordinary"`
	Recording []float64      `json:"recording"`
	Neighbour []float64      `json:"neighbour"`
	Claims    [][]float64    `json:"claims"`
	Lines     [][]any        `json:"lines"`
	Origin    map[string]any `json:"origin"`
	Expected  []string       `json:"expected"`
}
type mergeFixture struct {
	Clock     time.Time   `json:"clock"`
	Duration  float64     `json:"duration"`
	Ordinary  []float64   `json:"ordinary"`
	Recording []float64   `json:"recording"`
	Claim     []float64   `json:"claim"`
	Parent    []float64   `json:"parent"`
	Lines     [][]any     `json:"lines"`
	Cases     []mergeCase `json:"cases"`
}

func fixture(t *testing.T) mergeFixture {
	t.Helper()
	raw, err := os.ReadFile("../../../../../../backend/tests/integration/shared-read-rule-cases.json")
	if err != nil {
		t.Fatal(err)
	}
	var data struct {
		Mixed mergeFixture `json:"mixed_merge"`
	}
	if err := json.Unmarshal(raw, &data); err != nil || len(data.Mixed.Cases) != 30 {
		t.Fatalf("mixed_merge cases %d: %v", len(data.Mixed.Cases), err)
	}
	return data.Mixed
}
func (f mergeFixture) at(n float64) time.Time {
	return f.Clock.Add(time.Duration(n*1e6) * time.Microsecond)
}
func (f mergeFixture) part(id string, span []float64, speech any) map[string]any {
	return map[string]any{"id": id, "started_at": f.at(span[0]).Format(time.RFC3339Nano), "finished_at": f.at(span[1]).Format(time.RFC3339Nano), "speech": speech}
}

func (f mergeFixture) build(tc mergeCase) (readmodel.Row, *memory) {
	if tc.Ordinary == nil {
		tc.Ordinary = f.Ordinary
	}
	if tc.Recording == nil {
		tc.Recording = f.Recording
	}
	if tc.Claims == nil {
		tc.Claims = [][]float64{f.Claim}
	}
	if tc.Lines == nil {
		tc.Lines = f.Lines
	}
	plain := f.part("plain", tc.Ordinary, "ordinary")
	parts := []any{plain, f.part("card", tc.Recording, "v3")}
	earlier := []any{}
	if tc.Nested || tc.Leaves > 0 {
		earlier = append(earlier, "plain")
		parts[0] = f.part("prior", f.Parent, slices.Repeat([]any{plain}, max(1, tc.Leaves)))
	}
	if tc.Reverse {
		slices.Reverse(parts)
	}
	for i := range tc.Origins {
		earlier = append(earlier, fmt.Sprintf("other%d", i))
	}
	direct := []any{as[map[string]any](parts[0])["id"], as[map[string]any](parts[1])["id"]}
	meta := map[string]any{"source_details": parts, "source_conversation_ids": direct, "earlier_source_ids": earlier}
	lines := []any{}
	for _, line := range tc.Lines {
		lines = append(lines, map[string]any{"text": line[0], "start": line[1], "end": line[2], "is_user": true})
	}
	row := readmodel.Row{"id": "visible", "started_at": f.Clock, "created_at": f.Clock, "finished_at": f.at(f.Duration), "status": "completed", "structured": map[string]any{"title": "Both"}, "merge_target_job_id": "job", "v3_derived": true, "v3_recording_ids": []any{"rec"}, "external_data": map[string]any{"merge_metadata": meta}, "transcript_segments": lines}
	claims := []any{}
	claim := func(id string, span []float64) map[string]any {
		return map[string]any{"conversation_id": id, "start": f.at(span[0]), "end": f.at(span[1])}
	}
	for _, span := range tc.Claims {
		claims = append(claims, claim("visible", span))
	}
	if tc.Neighbour != nil {
		claims = append(claims, claim("sibling", tc.Neighbour))
	}
	rec := map[string]any{"id": "rec", "recording": true, "claims": claims}
	if tc.Cut != "" {
		rec[tc.Cut] = []any{map[string]any{"start": f.Clock, "end": f.at(1)}}
	}
	docs := map[string]map[string]any{"conversations/rec": rec, "legal_holds/" + owner: {"active": tc.Hold}}
	if tc.Origin != nil {
		o := map[string]any{"id": "plain", "deleted": true, "sync_merged_into": "visible"}
		maps.Copy(o, tc.Origin)
		docs["conversations/plain"] = o
	}
	if tc.Deleted != "" {
		docs["deleted_conversations/"+tc.Deleted] = map[string]any{}
	}
	return row, &memory{docs: docs}
}

func words(row readmodel.Row) []string {
	var out []string
	for _, item := range as[[]any](row["transcript_segments"]) {
		out = append(out, as[string](as[map[string]any](item)["text"]))
	}
	return out
}

func TestSharedMixedMerge(t *testing.T) {
	f := fixture(t)
	for _, tc := range f.Cases {
		t.Run(tc.Name, func(t *testing.T) {
			row, mem := f.build(tc)
			check := func(view readmodel.Row, err error) {
				t.Helper()
				if err != nil || !slices.Equal(words(view), tc.Expected) {
					t.Fatalf("got %v (%v), want %v", words(view), err, tc.Expected)
				}
				if slices.Equal(tc.Expected, []string{"card"}) && as[map[string]any](view["structured"])["title"] != "" {
					t.Fatal("retained private notes")
				}
			}
			view, _, err := New(mem, owner).Project(row)
			check(view, err)
			page := OwnerPage(mem, owner)
			if err = page.PrepareMixed([]readmodel.Row{row}); err != nil {
				t.Fatal(err)
			}
			compact := maps.Clone(row)
			delete(compact, "transcript_segments")
			loaded := 0
			check(page.ProjectListed(compact, func() ([]any, error) { loaded++; return as[[]any](row["transcript_segments"]), nil }))
			if loaded != 1 {
				t.Fatalf("reloads %d", loaded)
			}
			shared, err := New(mem, owner).Shared(row)
			hidden := tc.Deleted != "" || tc.Origins > 0 || tc.Origin["is_locked"] == true || tc.Origin["v3_audio_erased"] == true || tc.Origin["v3_audio_purge_pending"] == true
			if hidden {
				if !errors.Is(err, ErrHidden) || shared != nil {
					t.Fatalf("shared origin not hidden: %v", err)
				}
			} else {
				check(shared, err)
			}
		})
	}
}

func TestMergeAuthority(t *testing.T) {
	f := fixture(t)
	for fail := 1; fail <= 5; fail++ {
		row, mem := f.build(mergeCase{})
		mem.fail, mem.err = fail, errors.New("unavailable")
		if view, _, err := New(mem, owner).Project(row); !errors.Is(err, ErrUnread) || view != nil {
			t.Fatalf("read %d returned %v, %v", fail, view, err)
		}
	}
	row, mem := f.build(mergeCase{Nested: true, Deleted: "plain", Origin: map[string]any{"sync_merged_into": "prior"}})
	mem.docs["deleted_conversations/plain"]["sync_merged_into"] = "prior"
	if got := New(mem, owner).OrdinaryAudio(row); !slices.Equal(got, [][2]time.Time{{f.Clock, f.at(2)}}) {
		t.Fatalf("redirect %v", got)
	}
	mem.docs["conversations/rec"]["v3_pending"] = true
	if got := New(mem, owner).OrdinaryAudio(row); len(got) != 0 {
		t.Fatal("pending recording without bounds")
	}
}

func TestMergeEdges(t *testing.T) {
	f := fixture(t)
	for _, block := range []string{"", "neighbour", "deleted_spans", "send_blocked_spans", "unclaimed"} {
		tc := mergeCase{Recording: []float64{6, 8}, Claims: [][]float64{{6, 8}}, Lines: [][]any{{"plain", 0., 1.}, {"edge", 7., 8.005}}}
		if block == "unclaimed" {
			tc.Recording[1] = 10
		}
		if block == "neighbour" {
			tc.Neighbour = []float64{8, 9}
		}
		row, mem := f.build(tc)
		if block == "deleted_spans" || block == "send_blocked_spans" {
			mem.docs["conversations/rec"][block] = []any{map[string]any{"start": f.at(8), "end": f.at(9)}}
		}
		view, _, err := New(mem, owner).Project(row)
		if err != nil || slices.Contains(words(view), "edge") != (block == "") {
			t.Errorf("%s got %v, %v", block, words(view), err)
		}
	}
}

func TestInvalidTree(t *testing.T) {
	f := fixture(t)
	for _, bad := range []string{"job", "id", "naive", "cycle", "parent", "repeat", "kind", "missing recording", "conflict", "unknown"} {
		t.Run(bad, func(t *testing.T) {
			row, mem := f.build(mergeCase{Nested: true})
			m := metadata(row)
			details := as[[]any](m["source_details"])
			parent, card := as[map[string]any](details[0]), as[map[string]any](details[1])
			first := as[map[string]any](as[[]any](parent["speech"])[0])
			m["earlier_source_ids"] = []any{"plain", "other", "branch"}
			switch bad {
			case "job":
				delete(row, "merge_target_job_id")
			case "id":
				row["id"] = "other"
			case "naive":
				first["started_at"] = "2026-01-01T00:00:00"
			case "cycle":
				first["via"] = []any{"plain"}
			case "parent":
				first["via"] = []any{"other"}
				parent["speech"] = []any{first, f.part("other", f.Ordinary, "ordinary")}
			case "repeat":
				parent["speech"] = []any{first, first}
			case "kind":
				delete(card, "speech")
			case "missing recording":
				card["speech"] = "ordinary"
			case "conflict":
				first["via"] = []any{"branch"}
				other := f.part("other", f.Recording, "v3")
				other["via"] = []any{"branch"}
				card["speech"] = []any{other}
			case "unknown":
				first["via"] = []any{"unknown"}
			}
			if leaves(row) != nil {
				t.Fatal("invalid proof")
			}
			if bad != "id" {
				view, _, err := New(mem, owner).Project(row)
				if err != nil || !slices.Equal(words(view), []string{"card"}) || mem.reads != 2 {
					t.Fatalf("invalid proof read origins: %v, %d, %v", words(view), mem.reads, err)
				}
			}
		})
	}
}

func TestMergeOriginLimit(t *testing.T) {
	f := fixture(t)
	row, _ := f.build(mergeCase{Nested: true})
	m := metadata(row)
	prior := as[map[string]any](as[[]any](m["source_details"])[0])
	var ids, parts []any
	for i := range mergeLimit - 1 {
		id := fmt.Sprintf("leaf%d", i)
		ids = append(ids, id)
		parts = append(parts, f.part(id, f.Ordinary, "ordinary"))
		m["earlier_source_ids"], prior["speech"] = ids, parts
		if i == mergeLimit-3 && len(leaves(row)) != mergeLimit-1 {
			t.Fatal("proof at 500 origins refused")
		}
	}
	if leaves(row) != nil {
		t.Fatal("501 origins accepted")
	}
}

func TestMixedSharedDonors(t *testing.T) {
	f := fixture(t)
	for _, backing := range []bool{false, true} {
		row, mem := f.build(mergeCase{})
		source := map[string]any(row)
		if backing {
			source = mem.docs["conversations/rec"]
		}
		source["sync_merged_from"] = []any{"donor"}
		if _, err := New(mem, owner).Shared(row); err != nil {
			t.Fatal(err)
		}
		mem.docs["deleted_conversations/donor"] = map[string]any{}
		if got, err := New(mem, owner).Shared(row); !errors.Is(err, ErrHidden) || got != nil {
			t.Fatal("deleted donor visible", got, err)
		}
	}
}
