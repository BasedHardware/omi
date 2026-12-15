package homeproject

import (
	"errors"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/readmodeltest"
)

// The recorder's pinned clock and environment (GOLDENS.md "Pinned environment"): no Home
// variable is set, so every one reads its default, and HomeConfig is empty.
var (
	tapNow    = time.Date(2026, 12, 8, 12, 0, 0, 0, time.UTC)
	tapConfig = readmodel.HomeConfig{}
	// maskedAt stands in for a masked store update time (readmodeltest.ServerTimestamp).
	maskedAt = time.Date(2026, 12, 8, 12, 34, 56, 123457000, time.UTC)
)

const (
	oracleHomeStep    = "utils.conversations.home_step:project"
	oracleHold        = "utils.conversations.transcribing_hold:project"
	oracleDeadline    = "utils.conversations.transcribing_hold:deadline"
	oracleAdmissions  = "utils.conversations.transcribing_hold:read_admissions"
	oracleHistorical  = "utils.conversations.historical_projection:project"
	oracleRedact      = "utils.conversations.render:redact_conversation_for_list"
	oracleRedactBatch = "utils.conversations.render:redact_conversations_for_list"
)

// TestRecordedTaps replays every recorded call of the Python functions C10 ports, one Go
// step per oracle, and requires the same projection (and the same deadline) on every tap.
func TestRecordedTaps(t *testing.T) {
	taps := readmodeltest.Load(t, "testdata/goldens")
	count := map[string]int{}
	for _, tap := range taps {
		if tap.Error != "" && tap.Oracle != oracleAdmissions {
			t.Errorf("%s %s: Python raised %s; only read_admissions raises in this corpus", tap.Case, tap.Oracle, tap.Error)
			continue
		}
		in := of[map[string]any](t, unmaskTaps(readmodeltest.Input(t, tap)))
		want := readmodeltest.Return(t, tap)
		count[tap.Oracle]++
		p := newProjector(tapConfig, tapNow)
		var got any
		switch tap.Oracle {
		case oracleHomeStep:
			row := cloneMap(of[map[string]any](t, in["row"]))
			p.homeStep(row, of[bool](t, in["show_held"]))
			got = row
		case oracleHold:
			row := cloneMap(of[map[string]any](t, in["row"]))
			homeList := false // the detail route's call passes no home_list
			if v, ok := in["home_list"]; ok {
				homeList = of[bool](t, v)
			}
			p.holdProject(row, homeList, admissionOf(t, tap, in["admission"]))
			got = row
		case oracleDeadline:
			got = p.deadline(of[map[string]any](t, in["row"]))
		case oracleHistorical:
			row := cloneMap(of[map[string]any](t, in["row"]))
			p.historical(row)
			got = row
		case oracleRedact:
			row := cloneMap(of[map[string]any](t, in["conv"]))
			p.redactForList(row)
			got = row
		case oracleRedactBatch:
			var rows []any
			for _, c := range of[[]any](t, in["conversations"]) {
				row := cloneMap(of[map[string]any](t, c))
				p.redactForList(row)
				rows = append(rows, row)
			}
			got = rows
		case oracleAdmissions:
			// read_admissions is _pending_admission over every row with an id, then a job read the
			// integration makes. C10 owns the predicate: it raises where Python raises, and Python
			// answers only for rows it selects. The answers reach C10 as ListRowInputs.Admission
			// and DetailHold's a (the composed test below).
			pending := map[string]bool{}
			for _, r := range of[[]any](t, in["rows"]) {
				row := of[map[string]any](t, r)
				if id, ok := row["id"].(string); ok && id != "" && p.pendingAdmission(row) {
					pending[id] = true
				}
			}
			if tap.Error != "" {
				if p.err == nil || !strings.HasPrefix(tap.Error, "TypeError") {
					t.Errorf("%s %s: Python raised %s, Go raises %v", tap.Case, tap.Oracle, tap.Error, p.err)
				}
				continue
			}
			answered := map[string]any{}
			for id, state := range of[map[string]any](t, want) {
				if !pending[id] || (state != "processing" && state != "allowance_held") {
					t.Errorf("%s: Python answers %v for %s, which Go does not select", tap.Case, state, id)
				}
				answered[id] = state
			}
			got = answered
		default:
			t.Errorf("%s: oracle %s has no Go step", tap.Case, tap.Oracle)
			continue
		}
		if p.err != nil {
			t.Errorf("%s %s: Go raises %s where Python answered", tap.Case, tap.Oracle, p.err.Reason)
			continue
		}
		readmodeltest.Equal(t, tap, maskTaps(got), want)
	}
	t.Logf("%d taps replayed: %v", len(taps), count)
}

// TestRecordedListRowsAndDetailHolds composes the exported steps: each served list row's
// ListRow from its home_step input equals Python's redacted row, and each detail
// DetailHold from its transcribing_hold input equals Python's historical projection.
func TestRecordedListRowsAndDetailHolds(t *testing.T) {
	taps := readmodeltest.Load(t, "testdata/goldens", oracleAdmissions, oracleHomeStep, oracleHold, oracleHistorical, oracleRedact)
	var list, detail, refused int
	admissions := map[string]any{} // the case's read_admissions answer, by row id
	for i := 0; i < len(taps); i++ {
		tap := taps[i]
		switch tap.Oracle {
		case oracleAdmissions:
			admissions = map[string]any{}
			if tap.Error == "" {
				admissions = of[map[string]any](t, readmodeltest.Return(t, tap))
				continue
			}
			// Python raises before it projects any row, so the request answers 500: Go must
			// refuse the page, whatever admission the integration passes.
			var raised bool
			for _, r := range of[[]any](t, unmaskTaps(readmodeltest.Input(t, tap)["rows"])) {
				_, err := ListRow(of[map[string]any](t, r), readmodel.ListRowInputs{Now: tapNow, Config: tapConfig})
				var raise *RaiseError
				raised = raised || errors.As(err, &raise)
			}
			if !raised {
				t.Errorf("%s: Python raised %s in read_admissions; Go serves every row", tap.Case, tap.Error)
			}
			refused++
		case oracleHomeStep:
			// finish_page: home_step, hold(home_list), historical, redact, per row.
			if i+3 >= len(taps) || taps[i+3].Oracle != oracleRedact || taps[i+3].Case != tap.Case {
				t.Fatalf("%s: home_step tap %d not followed by its redaction", tap.Case, i)
			}
			in := of[map[string]any](t, unmaskTaps(readmodeltest.Input(t, tap)))
			row := of[map[string]any](t, in["row"])
			var adm *readmodel.Admission
			if id, ok := row["id"].(string); ok {
				adm = admissionOf(t, tap, admissions[id])
			}
			served, err := ListRow(row, readmodel.ListRowInputs{
				ShowHeld: of[bool](t, in["show_held"]), Admission: adm, Now: tapNow, Config: tapConfig,
			})
			if err != nil {
				t.Errorf("%s: ListRow: %v", tap.Case, err)
				continue
			}
			want := of[map[string]any](t, readmodeltest.Return(t, taps[i+3]))
			if truthy(want["is_locked"]) {
				delete(want, "home_list_transcript_evidence") // the router's locked-row pop
			}
			readmodeltest.Equal(t, tap, maskTaps(map[string]any(served)), want)
			list++
			i += 3
		case oracleHold:
			if _, homeList := readmodeltest.Input(t, tap)["home_list"]; homeList {
				t.Fatalf("%s: list hold tap %d outside a finish_page run", tap.Case, i)
			}
			if i+1 >= len(taps) || taps[i+1].Oracle != oracleHistorical || taps[i+1].Case != tap.Case {
				t.Fatalf("%s: detail hold tap %d not followed by its historical projection", tap.Case, i)
			}
			in := of[map[string]any](t, unmaskTaps(readmodeltest.Input(t, tap)))
			row, err := DetailHold(of[map[string]any](t, in["row"]), admissionOf(t, tap, in["admission"]), tapNow, tapConfig)
			if err != nil {
				t.Errorf("%s: DetailHold: %v", tap.Case, err)
				continue
			}
			readmodeltest.Equal(t, tap, maskTaps(map[string]any(row)), readmodeltest.Return(t, taps[i+1]))
			detail++
			i++
		default:
			t.Fatalf("%s: unpaired %s tap %d", tap.Case, tap.Oracle, i)
		}
	}
	t.Logf("%d list rows and %d detail holds composed; %d raising pages refused", list, detail, refused)
}

func admissionOf(t *testing.T, tap readmodeltest.Tap, v any) *readmodel.Admission {
	t.Helper()
	if v == nil {
		return nil
	}
	s, ok := v.(string)
	if !ok {
		t.Fatalf("%s: admission %T", tap.Case, v)
	}
	a := readmodel.Admission(s)
	return &a
}

func unmaskTaps(v any) any {
	switch x := v.(type) {
	case string:
		if x == readmodeltest.ServerTimestamp {
			return maskedAt
		}
	case map[string]any:
		for k, e := range x {
			x[k] = unmaskTaps(e)
		}
	case []any:
		for i, e := range x {
			x[i] = unmaskTaps(e)
		}
	}
	return v
}

func maskTaps(v any) any {
	switch x := v.(type) {
	case time.Time:
		if x.Equal(maskedAt) {
			return readmodeltest.ServerTimestamp
		}
	case map[string]any:
		out := make(map[string]any, len(x))
		for k, e := range x {
			out[k] = maskTaps(e)
		}
		return out
	case []any:
		out := make([]any, len(x))
		for i, e := range x {
			out[i] = maskTaps(e)
		}
		return out
	}
	return v
}

// of is v as a T, or the test stops: a recorded value of another type is a corpus change.
func of[T any](tb testing.TB, v any) T {
	tb.Helper()
	x, ok := v.(T)
	if !ok {
		tb.Fatalf("goldens: %T where %T was expected", v, x)
	}
	return x
}
