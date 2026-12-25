package batchcompare

import (
	"encoding/json"
	"os"
	"slices"
	"testing"
)

const recordOracle = "testdata/record/golden.json"

func loadRecordOracle(t *testing.T) map[string]RecordCase {
	t.Helper()
	cases, err := DecodeRecordCases(mustReadOracle(t, recordOracle))
	if err != nil {
		t.Fatal(err)
	}
	byName := map[string]RecordCase{}
	for _, c := range cases {
		if len(c.Steps) == 0 {
			t.Fatalf("%s: no steps", c.Name)
		}
		byName[c.Name] = c
	}
	return byName
}

func asMap(t *testing.T, v any) map[string]any {
	t.Helper()
	m, ok := v.(map[string]any)
	if !ok {
		t.Fatalf("want map[string]any, got %T", v)
	}
	return m
}

func asSlice(t *testing.T, v any) []any {
	t.Helper()
	s, ok := v.([]any)
	if !ok {
		t.Fatalf("want []any, got %T", v)
	}
	return s
}

func recordWrite(t *testing.T, step RecordStep) map[string]any {
	t.Helper()
	changes := asMap(t, step.Expected.Changes)
	write := asMap(t, changes["conversations/"+step.Input.TargetID])
	fields := asMap(t, write["Fields"])
	if write["Operation"] != "update" || fields == nil {
		t.Fatalf("record step does not update its target: %v", changes)
	}
	return fields
}

func segmentIDs(fields map[string]any) []string {
	var ids []string
	segments, ok := fields["transcript_segments"].([]any)
	if !ok {
		return ids
	}
	for _, raw := range segments {
		row, ok := raw.(map[string]any)
		if !ok {
			continue
		}
		if id, ok := row["id"].(string); ok {
			ids = append(ids, id)
		}
	}
	return ids
}

// The oracle is only useful if the Python semantics it pins are the ones the
// record lane depends on. Each case asserts its distinguishing outcome.
func TestRecordOracleCoversReplacementSemantics(t *testing.T) {
	t.Parallel()
	cases := loadRecordOracle(t)
	for _, test := range []struct {
		name  string
		check func(span, fields map[string]any) bool
	}{
		{"record-provisional-replace", func(span, f map[string]any) bool {
			return span["whole_native_record"] == true && !slices.Contains(segmentIDs(f), "provisional-line") &&
				len(segmentIDs(f)) == 1 && f["sync_live_target"] == true && f["v3_manual_end"] == nil
		}},
		{"record-manual-end", func(span, f map[string]any) bool {
			return span["whole_native_record"] == true && f["v3_manual_end"] == true && f["v3_pending"] == true &&
				f["v3_pending_since"] != nil
		}},
		{"record-partial-preserve", func(span, f map[string]any) bool {
			ids := segmentIDs(f)
			return span["preserve_existing"] == true && span["whole_native_record"] == false &&
				len(ids) == 2 && ids[0] == "kept-line"
		}},
		{"record-held-sibling", func(span, f map[string]any) bool {
			ids := segmentIDs(f)
			return span["whole_native_record"] == false && len(ids) == 2 && ids[1] == "held-line" &&
				f["v3_manual_end"] == nil && f["v3_manual_end_requested"] == true
		}},
		{"record-restore-pending", func(_, f map[string]any) bool { return f["discarded"] == true }},
		{"record-automatic-discard-revived", func(_, f map[string]any) bool {
			return f["discarded"] == false && f["relevance_decision"] == nil
		}},
		{"record-terminal-empty", func(span, f map[string]any) bool {
			receipt, ok := f["record_transcription_empty"].(map[string]any)
			return span["terminal_empty_outcome"] == "silence" && ok && receipt != nil && len(segmentIDs(f)) == 0
		}},
	} {
		c, ok := cases[test.name]
		if !ok {
			t.Errorf("%s: missing from the oracle", test.name)
			continue
		}
		step := c.Steps[len(c.Steps)-1]
		if !test.check(step.Span, recordWrite(t, step)) {
			t.Errorf("%s: Python outcome no longer shows the case's semantics", test.name)
		}
		if step.Firestore.Reads == nil || step.Firestore.Writes == nil || *step.Firestore.Writes != 1 {
			t.Errorf("%s: oracle lacks per-part Firestore counts", test.name)
		}
	}
}

func cloneRecordPlan(t *testing.T, plan RecordReplacementPlan) RecordReplacementPlan {
	t.Helper()
	raw, err := json.Marshal(plan)
	if err != nil {
		t.Fatal(err)
	}
	var out RecordReplacementPlan
	if err := json.Unmarshal(raw, &out); err != nil {
		t.Fatal(err)
	}
	return out
}

func TestRecordReplacementComparatorMutations(t *testing.T) {
	t.Parallel()
	step := loadRecordOracle(t)["record-held-sibling"].Steps[0]
	python := step.Expected
	if report := CompareRecordReplacement(python, cloneRecordPlan(t, python)); report.InputError || report.GateCount != 0 {
		t.Fatalf("identical plans differ: %+v", report)
	}
	fields := func(plan RecordReplacementPlan) map[string]any {
		return asMap(t, asMap(t, asMap(t, plan.Changes)["conversations/record"])["Fields"])
	}
	for _, test := range []struct {
		name, path string
		mutate     func(*RecordReplacementPlan)
	}{
		{"manual end stamped", "/Changes/conversations~1record/Fields/v3_manual_end", func(p *RecordReplacementPlan) {
			fields(*p)["v3_manual_end"] = true
		}},
		{"revision dropped", "/Changes/conversations~1record/Fields/sync_content_revision", func(p *RecordReplacementPlan) {
			delete(fields(*p), "sync_content_revision")
		}},
		{"held text replaced", "/Transcript/1/text", func(p *RecordReplacementPlan) {
			asMap(t, asSlice(t, p.Transcript)[1])["text"] = "changed"
		}},
		{"survivor missing", "/Survivors/0", func(p *RecordReplacementPlan) { p.Survivors = []any{} }},
		{"instant moved", "/Changes/conversations~1record/Fields/finished_at", func(p *RecordReplacementPlan) {
			fields(*p)["finished_at"] = "2023-11-14T22:20:07Z"
		}},
		{"read budget", "/firestore_budget/reads", func(p *RecordReplacementPlan) {
			reads := *p.Firestore.Reads + 1
			p.Firestore.Reads = &reads
		}},
	} {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()
			candidate := cloneRecordPlan(t, python)
			test.mutate(&candidate)
			report := CompareRecordReplacement(python, candidate)
			if report.InputError || !hasPath(report, test.path) {
				t.Fatalf("mutation escaped: %+v", report)
			}
		})
	}
	missing := cloneRecordPlan(t, python)
	missing.Firestore = nil
	if report := CompareRecordReplacement(python, missing); !report.InputError {
		t.Fatalf("one-sided Firestore counts qualified: %+v", report)
	}
}

func TestRecordReplacementInstants(t *testing.T) {
	t.Parallel()
	zero, one := uint64(0), uint64(1)
	counts := &FirestoreOperations{Reads: &one, Writes: &zero}
	python := RecordReplacementPlan{Changes: map[string]any{"at": "2023-11-14T22:20:04.750000+00:00"}, Firestore: counts}
	goPlan := RecordReplacementPlan{Changes: map[string]any{"at": "2023-11-14T22:20:04.75Z"}, Firestore: counts}
	if report := CompareRecordReplacement(python, goPlan); report.GateCount != 0 || report.InputError {
		t.Fatalf("one instant compared unequal: %+v", report)
	}
}

// mustReadOracle reads a committed oracle fixture; the family package does no I/O.
func mustReadOracle(t *testing.T, path string) []byte {
	t.Helper()
	raw, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	return raw
}

func TestRecordOracleRejectsAmbiguousInput(t *testing.T) {
	t.Parallel()
	for _, raw := range []string{`[] [{"Name":"omitted"}]`, `[{"Steps":[{"Firestore":{"reads":20,"reads":22}}]}]`} {
		if _, err := DecodeRecordCases([]byte(raw)); err == nil {
			t.Errorf("accepted invalid oracle %s", raw)
		}
	}
}
