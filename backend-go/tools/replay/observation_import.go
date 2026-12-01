package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
)

func corpusSHA256(corpus []byte) string {
	sum := sha256.Sum256(corpus)
	return hex.EncodeToString(sum[:])
}

func importObservations(raw, corpus []byte, digest, commit string, corpusOrder bool) ([]replayCase, error) {
	var capture struct {
		CommitSHA    string          `json:"commit_sha"`
		CorpusSHA256 string          `json:"corpus_sha256"`
		Cases        json.RawMessage `json:"cases"`
	}
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(&capture); err != nil || len(bytes.TrimSpace(raw[decoder.InputOffset():])) != 0 {
		return nil, errors.New("expected a JSON observation object with corpus_sha256 and cases")
	}
	if capture.CorpusSHA256 != digest {
		return nil, errors.New("observation corpus SHA-256 is missing or does not match the selected corpus")
	}
	if (corpusOrder || capture.CommitSHA != "") && capture.CommitSHA != commit {
		return nil, errors.New("observation commit SHA is missing or does not match the selected commit")
	}
	cases, err := decodeCases(capture.Cases)
	if err != nil {
		return nil, errors.New("invalid imported observation cases")
	}
	var selected struct {
		Cases []struct {
			Name string `json:"name"`
		} `json:"cases"`
	}
	if err := json.Unmarshal(corpus, &selected); err != nil || len(selected.Cases) == 0 {
		return nil, errors.New("invalid selected corpus cases")
	}
	positions := make(map[string]int, len(selected.Cases))
	for i, c := range selected.Cases {
		if _, exists := positions[c.Name]; c.Name == "" || exists {
			return nil, errors.New("missing or duplicate case name in the selected corpus")
		}
		positions[c.Name] = i
	}
	ordered := make([]replayCase, len(selected.Cases))
	for i, c := range cases {
		position, known := positions[c.Name]
		if !known {
			return nil, fmt.Errorf("unexpected observation case name at entry %d", i+1)
		}
		if ordered[position].Name != "" {
			return nil, fmt.Errorf("duplicate observation case name at entry %d", i+1)
		}
		ordered[position] = c
	}
	for i, c := range selected.Cases {
		if ordered[i].Name == "" {
			return nil, fmt.Errorf("missing observation for selected case %q", c.Name)
		}
	}
	if corpusOrder {
		return ordered, nil
	}
	return cases, nil
}

func invalidObservationReport(commit, digest string, err error) report {
	return report{
		Version: 1, CommitSHA: commit, CorpusSHA256: digest, InputError: err.Error(),
		Diagnostic: &invalidInputDiagnostic{
			CohortGate: "closed", R7OperationBudget: map[string]string{"status": "invalid"},
		},
		Cases: []caseReport{}, CostRows: []costRow{}, OperationTable: []operationRow{},
	}
}

func compareImportedObservations(raw, corpus []byte, commit, digest string, private bool) (report, error) {
	cases, err := importObservations(raw, corpus, digest, commit, private)
	if err != nil {
		if private {
			return report{}, errors.New("invalid private observations or corpus binding")
		}
		return report{}, err
	}

	result, err := compare(cases)
	if err != nil {
		if private {
			return report{}, errors.New("invalid private comparison evidence")
		}
		return report{}, err
	}
	result.CommitSHA = commit
	result.CorpusSHA256 = digest
	if private {
		stripPrivateImportDetails(&result)
	} else {
		stripReportValues(&result)
	}
	return result, nil
}

func stripPrivateImportDetails(result *report) {
	for i, entry := range result.Cases {
		// Names, document paths, status text, and nested diagnostics can all
		// carry input values. Build each public case from fixed labels and counts.
		id := fmt.Sprintf("case-%03d", i+1)
		cost := entry.Cost
		cost.Python.TokenBasis = ""
		cost.Go.TokenBasis = ""
		public := caseReport{
			replayCase:  replayCase{Name: id},
			Cost:        cost,
			Differences: make([]difference, 0, len(entry.Differences)),
		}
		if len(entry.Errors) != 0 {
			public.Errors = map[string]string{"comparison": "execution_error"}
		}
		for _, diff := range entry.Differences {
			summary := difference{Kind: "unexplained"}
			if diff.Reason != "" {
				summary.Kind = "reviewed"
				summary.Reason = "reviewed comparator rule"
			}
			public.Differences = append(public.Differences, summary)
		}
		result.Cases[i] = public
		result.CostRows[i] = costRow{Case: id, Python: cost.Python, Go: cost.Go}
		result.OperationTable[i].Case = id
		result.OperationTable[i].GoTopOperationSources = []operationSourceRow{}
	}
}
