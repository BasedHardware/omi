package rules_test

import (
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
)

func at(s string) time.Time {
	t, err := time.Parse(time.RFC3339Nano, s)
	if err != nil {
		panic(err)
	}
	return t
}

func TestNormalizeFillsWhatOldRowsOmit(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name string
		in   rules.Fields
		want rules.Fields
	}{
		{
			name: "a row with no completed and no status reads as an open active task",
			in:   rules.Fields{"description": "x"},
			want: rules.Fields{"status": "active", "completed": false},
		},
		{
			name: "a null completed is treated as absent, never returned as null",
			in:   rules.Fields{"completed": nil},
			want: rules.Fields{"status": "active", "completed": false},
		},
		{
			name: "status is derived from completed when only completed is stored",
			in:   rules.Fields{"completed": true},
			want: rules.Fields{"status": "completed", "completed": true},
		},
		{
			name: "completed is derived from status when only status is stored",
			in:   rules.Fields{"status": "completed"},
			want: rules.Fields{"status": "completed", "completed": true},
		},
		{
			name: "a cancelled row is not completed",
			in:   rules.Fields{"status": "cancelled"},
			want: rules.Fields{"status": "cancelled", "completed": false},
		},
		{
			name: "owner, source, sort order and indent level get their defaults",
			in:   rules.Fields{},
			want: rules.Fields{"owner": "unknown", "source": "legacy", "sort_order": int64(0), "indent_level": int64(0)},
		},
		{
			name: "a stored value is never replaced by a default",
			in:   rules.Fields{"owner": "user", "source": "manual", "sort_order": int64(7)},
			want: rules.Fields{"owner": "user", "source": "manual", "sort_order": int64(7)},
		},
		{
			name: "a timestamp becomes a UTC instant",
			in:   rules.Fields{"due_at": at("2026-08-20T18:00:00+02:00")},
			want: rules.Fields{"due_at": at("2026-08-20T16:00:00Z")},
		},
		{
			name: "a string timestamp from an old row is parsed",
			in:   rules.Fields{"created_at": "2026-08-01T10:00:00Z", "due_at": "2026-08-20 16:00:00"},
			want: rules.Fields{"created_at": at("2026-08-01T10:00:00Z"), "due_at": at("2026-08-20T16:00:00Z")},
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			got := rules.Normalize(tc.in)
			for name, want := range tc.want {
				if !sameValue(got[name], want) {
					t.Errorf("%s = %#v, want %#v", name, got[name], want)
				}
			}
		})
	}
}

func sameValue(a, b any) bool {
	ta, aIsTime := a.(time.Time)
	tb, bIsTime := b.(time.Time)
	if aIsTime && bIsTime {
		return ta.Equal(tb) && ta.Location() == time.UTC
	}
	return a == b
}

func TestNormalizeDropsATimestampItCannotParseAndLeavesItsInputAlone(t *testing.T) {
	t.Parallel()
	in := rules.Fields{"due_at": "not-a-date", "completed": nil}
	got := rules.Normalize(in)
	if _, present := got["due_at"]; present {
		t.Errorf("unparseable due_at survived: %#v", got["due_at"])
	}
	if _, present := in["completed"]; !present || in["due_at"] != "not-a-date" {
		t.Errorf("Normalize changed its input: %#v", in)
	}
	if provenance, ok := got["provenance"].([]any); !ok || len(provenance) != 0 {
		t.Errorf("provenance default = %#v, want an empty list", got["provenance"])
	}
}

func TestProjectRefusesARowThatBreaksTheResponseContract(t *testing.T) {
	t.Parallel()
	valid := func() rules.Fields {
		return rules.Normalize(rules.Fields{"description": "Buy milk"})
	}
	cases := []struct {
		name   string
		id     string
		mutate func(rules.Fields)
		bad    bool
	}{
		{name: "a minimal normalized row is shown", id: "a1"},
		{name: "a row with no description is malformed", id: "a1", mutate: func(f rules.Fields) { delete(f, "description") }, bad: true},
		{name: "a description that is not text is malformed", id: "a1", mutate: func(f rules.Fields) { f["description"] = int64(3) }, bad: true},
		{name: "a status outside the closed set is malformed", id: "a1", mutate: func(f rules.Fields) { f["status"] = "paused" }, bad: true},
		{name: "a null status is malformed", id: "a1", mutate: func(f rules.Fields) { f["status"] = nil }, bad: true},
		{name: "an owner outside the closed set is malformed", id: "a1", mutate: func(f rules.Fields) { f["owner"] = "team" }, bad: true},
		{name: "a null owner reads as unknown", id: "a1", mutate: func(f rules.Fields) { f["owner"] = nil }},
		{name: "a priority outside the closed set is malformed", id: "a1", mutate: func(f rules.Fields) { f["priority"] = "urgent" }, bad: true},
		{name: "a due confidence above one is malformed", id: "a1", mutate: func(f rules.Fields) { f["due_confidence"] = 1.5 }, bad: true},
		{name: "a whole-number float sort order is accepted", id: "a1", mutate: func(f rules.Fields) { f["sort_order"] = 3.0 }},
		{name: "a whole-number decimal text sort order is accepted", id: "a1", mutate: func(f rules.Fields) { f["sort_order"] = "12.0" }},
		{name: "a fractional text sort order is malformed", id: "a1", mutate: func(f rules.Fields) { f["sort_order"] = "1.5" }, bad: true},
		{name: "a fractional sort order is malformed", id: "a1", mutate: func(f rules.Fields) { f["sort_order"] = 3.5 }, bad: true},
		{name: "completed stored as the integer one is accepted", id: "a1", mutate: func(f rules.Fields) { f["completed"] = int64(1) }},
		{name: "a goal id with a slash is malformed", id: "a1", mutate: func(f rules.Fields) { f["goal_id"] = "g/1" }, bad: true},
		{name: "a document id outside the stable-id alphabet is malformed", id: "-bad"},
		{name: "a due value with an unknown kind is malformed", id: "a1", mutate: func(f rules.Fields) { f["due"] = map[string]any{"kind": "soon"} }, bad: true},
		{name: "a provenance entry that is not an object is malformed", id: "a1", mutate: func(f rules.Fields) { f["provenance"] = []any{"x"} }, bad: true},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			f := valid()
			if tc.mutate != nil {
				tc.mutate(f)
			}
			_, err := rules.Project(tc.id, f)
			wantBad := tc.bad || tc.id == "-bad"
			if got := errors.Is(err, rules.ErrMalformed); got != wantBad {
				t.Fatalf("malformed = %v (err %v), want %v", got, err, wantBad)
			}
		})
	}
}

func TestProjectDefaultsTaskIDToTheDocumentIDAndKeepsAStoredOne(t *testing.T) {
	t.Parallel()
	item, err := rules.Project("doc1", rules.Normalize(rules.Fields{"description": "x"}))
	if err != nil || item.TaskID != "doc1" || item.ID != "doc1" {
		t.Fatalf("item = %+v, err %v", item, err)
	}
	item, err = rules.Project("doc1", rules.Normalize(rules.Fields{"description": "x", "task_id": "task-9"}))
	if err != nil || item.TaskID != "task-9" {
		t.Fatalf("stored task_id not kept: %+v, err %v", item, err)
	}
}

func TestTruncateLockedShowsSeventyCharactersOfALockedItemOnly(t *testing.T) {
	t.Parallel()
	long := ""
	for range 80 {
		long += "é"
	}
	locked := rules.TruncateLocked(rules.Item{Description: long, IsLocked: true})
	if got := []rune(locked.Description); len(got) != 73 || string(got[70:]) != "..." {
		t.Errorf("locked description has %d characters: %q", len(got), locked.Description)
	}
	if open := rules.TruncateLocked(rules.Item{Description: long}); open.Description != long {
		t.Error("an unlocked description was truncated")
	}
	short := rules.TruncateLocked(rules.Item{Description: "short", IsLocked: true})
	if short.Description != "short" {
		t.Errorf("a short locked description changed: %q", short.Description)
	}
}

// wireCase is one case of contracts/parity/wire_action_item.json, read unchanged.
type wireCase struct {
	Name     string         `json:"name"`
	Payload  map[string]any `json:"payload"`
	Expected *struct {
		Parses      bool    `json:"parses"`
		Description string  `json:"description"`
		Completed   bool    `json:"completed"`
		DueUTC      *string `json:"due_utc"`
	} `json:"expected"`
	ExpectedByModel map[string]struct {
		Parses bool `json:"parses"`
	} `json:"expected_by_model"`
}

func parityFixture(t *testing.T, name string, dst any) {
	t.Helper()
	data, err := os.ReadFile(filepath.Join("..", "..", "..", "..", "..", "contracts", "parity", name))
	if err != nil {
		t.Fatalf("read parity fixture: %v", err)
	}
	if err := json.Unmarshal(data, dst); err != nil {
		t.Fatalf("decode parity fixture: %v", err)
	}
}

// TestWireVectorsDecodeAsTheBackendContractSays runs the cross-platform wire vectors
// through the same projection the routes answer with. The backend is on the strict side of
// the documented client split: an unparseable due_at is refused, never mapped to "no date".
func TestWireVectorsDecodeAsTheBackendContractSays(t *testing.T) {
	t.Parallel()
	var fixture struct {
		Cases []wireCase `json:"cases"`
	}
	parityFixture(t, "wire_action_item.json", &fixture)
	if len(fixture.Cases) == 0 {
		t.Fatal("the wire fixture has no cases")
	}
	for _, tc := range fixture.Cases {
		t.Run(tc.Name, func(t *testing.T) {
			t.Parallel()
			id, named := tc.Payload["id"].(string)
			if !named {
				t.Fatalf("%s: the payload has no id", tc.Name)
			}
			item, err := rules.Project(id, rules.Fields(tc.Payload))
			if tc.Expected == nil {
				if strict := tc.ExpectedByModel["strict_decode"]; strict.Parses || err == nil {
					t.Fatalf("a junk due_at must be refused; err = %v", err)
				}
				return
			}
			if err != nil {
				t.Fatalf("Project: %v", err)
			}
			if item.Description != tc.Expected.Description || item.Completed != tc.Expected.Completed {
				t.Errorf("item = %q completed=%v", item.Description, item.Completed)
			}
			switch {
			case tc.Expected.DueUTC == nil && item.DueAt != nil:
				t.Errorf("due_at = %v, want none", item.DueAt)
			case tc.Expected.DueUTC != nil && (item.DueAt == nil || !item.DueAt.Equal(at(*tc.Expected.DueUTC))):
				t.Errorf("due_at = %v, want %s", item.DueAt, *tc.Expected.DueUTC)
			}
		})
	}
}

// TestDueBucketVectorsHoldForBothModels runs contracts/parity/task_due_buckets.json
// unchanged: local calendar components, both sanctioned models pinned by every case.
func TestDueBucketVectorsHoldForBothModels(t *testing.T) {
	t.Parallel()
	var fixture struct {
		Cases []struct {
			Name     string            `json:"name"`
			Now      []int             `json:"now"`
			Due      []int             `json:"due"`
			Created  []int             `json:"created"`
			Expected map[string]string `json:"expected"`
		} `json:"cases"`
	}
	parityFixture(t, "task_due_buckets.json", &fixture)
	if len(fixture.Cases) == 0 {
		t.Fatal("the bucket fixture has no cases")
	}
	zone := time.FixedZone("local", -7*3600)
	local := func(c []int) *time.Time {
		if c == nil {
			return nil
		}
		v := time.Date(c[0], time.Month(c[1]), c[2], c[3], c[4], 0, 0, zone)
		return &v
	}
	models := map[string]rules.BucketModel{"fold_overdue": rules.FoldOverdue, "separate_overdue": rules.SeparateOverdue}
	for _, tc := range fixture.Cases {
		t.Run(tc.Name, func(t *testing.T) {
			t.Parallel()
			if len(tc.Expected) != len(models) {
				t.Fatalf("case pins %d models, want %d", len(tc.Expected), len(models))
			}
			for name, model := range models {
				if got := rules.DueBucket(model, *local(tc.Now), local(tc.Due), local(tc.Created)); got != tc.Expected[name] {
					t.Errorf("%s = %s, want %s", name, got, tc.Expected[name])
				}
			}
		})
	}
}
