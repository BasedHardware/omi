package batchcompare

import (
	"cmp"
	"encoding/json"
	"slices"
	"strconv"
)

// FirestoreOperations counts paired reads and writes over identical prepared
// input units. A missing counter and a measured zero are distinct.
type FirestoreOperations struct {
	Reads  *uint64 `json:"reads"`
	Writes *uint64 `json:"writes"`
}

func (counts *FirestoreOperations) complete() bool {
	return counts != nil && counts.Reads != nil && counts.Writes != nil
}

func firestoreOverages(python, goCounts *FirestoreOperations) []string {
	var overages []string
	if exceedsFirestoreBudget(*python.Reads, *goCounts.Reads) {
		overages = append(overages, "reads")
	}
	if exceedsFirestoreBudget(*python.Writes, *goCounts.Writes) {
		overages = append(overages, "writes")
	}
	return overages
}

func exceedsFirestoreBudget(reference, candidate uint64) bool {
	// The input-unit denominator is common. Compute the inclusive 5% allowance
	// without multiplying counters or rounding up.
	return candidate > reference && candidate-reference > reference/20
}

func firestoreEvidence(value any) *FirestoreOperations {
	if !shape(value, "reads writes") {
		return nil
	}
	evidence, _ := value.(map[string]any)
	reads, readsOK := firestoreCounter(evidence["reads"])
	writes, writesOK := firestoreCounter(evidence["writes"])
	if !readsOK || !writesOK {
		return nil
	}
	return &FirestoreOperations{Reads: &reads, Writes: &writes}
}

func firestoreCounter(value any) (uint64, bool) {
	number, ok := value.(json.Number)
	if !ok || !decimalInteger(number.String()) {
		return 0, false
	}
	n, err := strconv.ParseUint(number.String(), 10, 64)
	return n, err == nil
}

func firestoreRecordFindings(python, goRecords []Record) []Finding {
	left := make(map[recordAddress]*FirestoreOperations)
	right := make(map[recordAddress]*FirestoreOperations)
	for _, record := range python {
		if costs := firestoreEvidence(record.Evidence["firestore"]); costs != nil {
			left[addressFor(record)] = costs
		}
	}
	for _, record := range goRecords {
		if costs := firestoreEvidence(record.Evidence["firestore"]); costs != nil {
			right[addressFor(record)] = costs
		}
	}
	var findings []Finding
	for address, costs := range left {
		candidate, paired := right[address]
		if !paired {
			findings = append(findings, Finding{Side: "go", Path: "/evidence/firestore", Label: "missing_firestore_counts"})
			continue
		}
		for _, operation := range firestoreOverages(costs, candidate) {
			findings = append(findings, Finding{Side: "go", Path: "/evidence/firestore/" + operation, Label: "firestore_budget_exceeded"})
		}
	}
	for address := range right {
		if left[address] == nil {
			findings = append(findings, Finding{Side: "python", Path: "/evidence/firestore", Label: "missing_firestore_counts"})
		}
	}
	slices.SortFunc(findings, func(a, b Finding) int {
		return cmp.Or(cmp.Compare(a.Side, b.Side), cmp.Compare(a.Path, b.Path))
	})
	return findings
}
