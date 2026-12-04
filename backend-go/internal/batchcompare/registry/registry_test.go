package registry

import (
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/batchcompare"
)

type fixturePair struct {
	Python []json.RawMessage `json:"python"`
	Go     []json.RawMessage `json:"go"`
}

func fixture(t *testing.T, id, name string) batchcompare.Pair {
	t.Helper()
	data, err := os.ReadFile(filepath.Join("testdata", id+".json"))
	if err != nil {
		t.Fatal(err)
	}
	var cases map[string]fixturePair
	if err := json.Unmarshal(data, &cases); err != nil {
		t.Fatal(err)
	}
	rows, exists := cases[name]
	if !exists {
		t.Fatalf("missing fixture %s/%s", id, name)
	}
	return batchcompare.Pair{Python: decode(t, rows.Python), Go: decode(t, rows.Go)}
}

func decode(t *testing.T, data []json.RawMessage) []batchcompare.Record {
	t.Helper()
	records := make([]batchcompare.Record, 0, len(data))
	for _, raw := range data {
		record, err := batchcompare.Decode(raw)
		if err != nil {
			t.Fatalf("decode fixture: %v", err)
		}
		records = append(records, record)
	}
	return records
}

func TestRegistryCompleteness(t *testing.T) {
	t.Parallel()
	rules := ProposedRules()
	if len(rules) != 13 {
		t.Fatalf("rule count = %d", len(rules))
	}
	for _, rule := range rules {
		t.Run(rule.ID, func(t *testing.T) {
			t.Parallel()
			if len(rule.Tests.Negative) < 2 ||
				len(rule.Tests.Corpus) == 0 || len(rule.Python) == 0 || rule.Go == "" {
				t.Fatalf("incomplete proposed rule %s", rule.ID)
			}
			candidates := ProposedRules()
			for i := range candidates {
				candidates[i].Approval = Approval{Status: Proposed}
			}
			registry, err := Load(candidates, true)
			if err != nil {
				t.Fatal(err)
			}
			pair := fixture(t, rule.ID, fixtureName(t, rule, rule.Tests.Positive))
			report := batchcompare.Compare(pair.Python, pair.Go, registry)
			if report.InputError || report.GateCount == 0 || !labelled(report, rule.ID) {
				t.Fatalf("proposal should be what-if only: %+v", report)
			}
			for _, name := range rule.Tests.Negative {
				pair := fixture(t, rule.ID, fixtureName(t, rule, name))
				report := batchcompare.Compare(pair.Python, pair.Go, registry)
				if report.InputError || report.GateCount == 0 || labelled(report, rule.ID) {
					t.Fatalf("proposal accepted negative %s: %+v", name, report)
				}
			}
		})
	}
}

func fixtureName(t *testing.T, rule Rule, path string) string {
	t.Helper()
	id, name, ok := strings.Cut(path, "/")
	if !ok || id != rule.ID {
		t.Fatalf("invalid fixture reference %s", path)
	}
	return name
}

func labelled(report batchcompare.Report, id string) bool {
	return slices.ContainsFunc(report.Diffs, func(diff batchcompare.Diff) bool { return diff.RuleID == id })
}

func TestApprovedRuleDigests(t *testing.T) {
	t.Parallel()
	for _, rule := range ProposedRules() {
		t.Run(rule.ID, func(t *testing.T) {
			t.Parallel()
			digest, err := Digest(rule)
			if err != nil {
				t.Fatal(err)
			}
			if rule.Approval.Status == Approved && digest != rule.Approval.Digest {
				t.Fatalf("configured approval digest drifted for %s", rule.ID)
			}
			rule.Approval = Approval{Status: Approved, By: "David Zhang", At: "2026-01-02T00:00:00Z",
				Evidence: "ev-fixture", Digest: digest, Ruling: "R-20260102-01"}
			entry, err := Load([]Rule{rule}, true)
			if err != nil || entry.Statuses()[rule.ID] != string(Approved) {
				t.Fatalf("current approval refused: %v", err)
			}
			good := fixture(t, rule.ID, "positive")
			bad := fixture(t, rule.ID, "strict-twin")
			if report := batchcompare.Compare(good.Python, good.Go, entry); report.GateCount != 0 || !labelled(report, rule.ID) {
				t.Fatalf("matching approval failed: %+v", report)
			}
			if report := batchcompare.Compare(bad.Python, bad.Go, entry); report.GateCount == 0 || labelled(report, rule.ID) {
				t.Fatalf("approval hid a strict violation: %+v", report)
			}
			rule.Go += " Informative reference change."
			if after, digestErr := Digest(rule); digestErr != nil || after != digest {
				t.Fatalf("informative edit changed digest: %s; %v", after, digestErr)
			}
			rule.Name += "-normative-edit"
			drifted, err := Load([]Rule{rule}, false)
			if err != nil || drifted.Statuses()[rule.ID] != string(Proposed) {
				t.Fatalf("digest drift retained approval: %v", err)
			}
			if report := batchcompare.Compare(good.Python, good.Go, drifted); report.GateCount == 0 || labelled(report, rule.ID) {
				t.Fatalf("digest drift kept an active label: %+v", report)
			}
		})
	}
}

func TestLoaderRefusesStrictMatch(t *testing.T) {
	t.Parallel()
	for _, match := range []Match{
		{Boundary: "projection_assign", Path: "/edit/transcript", Side: PythonOnly},
		{Boundary: "merge_commit", Side: PythonOnly, Reason: "chain_repair"},
		{Boundary: "merge_commit", Path: "/shared/late", Side: PythonOnly},
		{Boundary: "usage_commit", Path: "/shared/charged_s", Side: PythonOnly},
		{Boundary: "status_view", Path: "/shared/status", Side: PythonOnly},
		{Boundary: "intake", Side: GoOnly, Reason: "admission_pin"},
		{Boundary: "status_view", Path: "/duration/poll_after_s", Side: Both},
		{Boundary: "complete", Path: "/paid", Side: PythonOnly},
		{Boundary: "complete", Path: "/external/0", Side: PythonOnly},
		{Boundary: "retry", Path: "/duration", Side: PythonOnly},
	} {
		rule := gb11()
		rule.Match = []Match{match}
		rule.Caps = append(rule.Caps, Regrain, InternalDuration)
		if _, err := Load([]Rule{rule}, true); !errors.Is(err, ErrInvalidRule) {
			t.Errorf("loaded unsafe match %+v: %v", match, err)
		}
	}
}

func TestIncompleteProvenanceRefusesRule(t *testing.T) {
	t.Parallel()
	entry, err := Load(ProposedRules(), true)
	if err != nil {
		t.Fatal(err)
	}
	pair := fixture(t, "GB-06", "positive")
	delete(pair.Go[0].Evidence, "provenance")
	report := batchcompare.Compare(pair.Python, pair.Go, entry)
	if report.GateCount != 1 || labelled(report, "GB-06") {
		t.Fatalf("missing provenance did not block annotation: %+v", report)
	}
}
