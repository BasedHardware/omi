package batchcompare

import (
	"bytes"
	"encoding/json"
	"os"
	"time"
)

// RecordReplacementPlan is one part's decoded record-replacement plan for
// identical prepared input: the conversation chosen, transcript, surviving
// new segments and the decoded writes keyed by owner-relative path. Firestore
// counts the documents the implementation read and wrote for this part.
type RecordReplacementPlan struct {
	ConversationID string               `json:"ConversationID"`
	Created        bool                 `json:"Created"`
	Transcript     any                  `json:"Transcript"`
	Survivors      any                  `json:"Survivors"`
	Changes        any                  `json:"Changes"`
	Firestore      *FirestoreOperations `json:"Firestore,omitempty"`
}

// RecordCase is one Python replay-oracle case for provisional-record
// replacement, written by testdata/record/generate.py. Each step is one part
// of the unit, replayed against the snapshot the previous part produced.
type RecordCase struct {
	Name                 string           `json:"Name"`
	Unit                 map[string]any   `json:"Unit"`
	Payload              map[string]any   `json:"Payload"`
	Binding              RecordBinding    `json:"Binding"`
	Obligations          []map[string]any `json:"Obligations"`
	TerminalEmptyOutcome string           `json:"TerminalEmptyOutcome"`
	Steps                []RecordStep     `json:"Steps"`
}

// RecordBinding is the frozen record binding of the case.
type RecordBinding struct {
	TargetID   string   `json:"TargetID"`
	SegmentIDs []string `json:"SegmentIDs"`
	Native     bool     `json:"Native"`
	Partial    bool     `json:"Partial"`
}

// RecordStep is one part's prepared input and Python's plan.
type RecordStep struct {
	PartIndex int                   `json:"PartIndex"`
	Built     map[string]any        `json:"Built"`
	Span      map[string]any        `json:"Span"`
	Input     RecordStepInput       `json:"Input"`
	Expected  RecordReplacementPlan `json:"Expected"`
	Firestore FirestoreOperations   `json:"Firestore"`
}

// RecordStepInput is the decoded snapshot the part was planned against.
type RecordStepInput struct {
	OwnerID  string                    `json:"OwnerID"`
	Incoming map[string]any            `json:"Incoming"`
	Rows     map[string]map[string]any `json:"Rows"`
	TargetID string                    `json:"TargetID"`
	Now      time.Time                 `json:"Now"`
	Policy   map[string]bool           `json:"Policy"`
}

// LoadRecordCases reads the Python oracle. Numbers stay exact; timestamps
// stay RFC 3339 strings for the caller to decode where its rules need them.
func LoadRecordCases(path string) ([]RecordCase, error) {
	raw, err := os.ReadFile(path) //nolint:gosec // G304: oracle fixture path from caller/test
	if err != nil {
		return nil, err
	}
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.UseNumber()
	var cases []RecordCase
	if err := decoder.Decode(&cases); err != nil {
		return nil, err
	}
	for i := range cases {
		for j := range cases[i].Steps {
			step := &cases[i].Steps[j]
			step.Expected.Firestore = &FirestoreOperations{Reads: step.Firestore.Reads, Writes: step.Firestore.Writes}
		}
	}
	return cases, nil
}

// CompareRecordReplacement compares two plans field for field: every path in
// the chosen conversation, the ordered transcript and survivors and each
// decoded write, with missing and null kept distinct. Timestamps compare as
// instants, so Python isoformat and Go RFC 3339 encodings of one time agree.
// Both plans must carry Firestore counts, and the second may exceed the first
// by at most 5% per operation.
func CompareRecordReplacement(python, goPlan RecordReplacementPlan) Report {
	report := Report{Diffs: []Diff{}, Findings: []Finding{}}
	if !python.Firestore.complete() || !goPlan.Firestore.complete() {
		report.InputError = true
		return report
	}
	left, leftErr := recordPlanTree(python)
	right, rightErr := recordPlanTree(goPlan)
	if leftErr != nil || rightErr != nil {
		report.InputError = true
		return report
	}
	var differences []fieldDifference
	compareValue(&differences, "", left, right)
	for _, difference := range differences {
		report.Diffs = append(report.Diffs, Diff{Boundary: "record", Path: difference.path, Kind: difference.kind,
			Class: "record", Label: "go_gap"})
		report.GateCount++
	}
	for _, operation := range firestoreOverages(python.Firestore, goPlan.Firestore) {
		report.finalDiff("record", "firestore_budget/"+operation, "")
	}
	return report
}

func recordPlanTree(plan RecordReplacementPlan) (any, error) {
	plan.Firestore = nil
	raw, err := json.Marshal(plan)
	if err != nil {
		return nil, err
	}
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.UseNumber()
	var tree any
	if err := decoder.Decode(&tree); err != nil {
		return nil, err
	}
	return instants(tree), nil
}

// instants rewrites every RFC 3339 string to one UTC encoding.
func instants(value any) any {
	switch v := value.(type) {
	case map[string]any:
		for key, child := range v {
			v[key] = instants(child)
		}
	case []any:
		for i, child := range v {
			v[i] = instants(child)
		}
	case string:
		if at, err := time.Parse(time.RFC3339Nano, v); err == nil {
			return at.UTC().Format(time.RFC3339Nano)
		}
	}
	return value
}
