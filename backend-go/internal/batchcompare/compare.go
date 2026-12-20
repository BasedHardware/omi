package batchcompare

import (
	"cmp"
	"encoding/json"
	"maps"
	"math"
	"slices"
	"strconv"
)

type recordAddress struct {
	caseName string
	key      Key
}

func addressFor(record Record) recordAddress {
	return recordAddress{record.Envelope.Case, record.Key}
}

// Compare validates and joins both streams and checks strict outcomes before
// evaluating rule candidates. Passing nil uses NoRules.
func Compare(python, goRecords []Record, rules RuleSet) Report {
	report := Report{Diffs: []Diff{}, Findings: []Finding{}}
	pair := cleanPair(python, goRecords, &report)
	if report.InputError {
		return report
	}
	left, leftOK := streamIndex(pair.Python)
	right, rightOK := streamIndex(pair.Go)
	if !leftOK || !rightOK {
		report.InputError = true
		return report
	}
	report.Diffs = compareRecords(left, right)
	report.Diffs = append(report.Diffs, comparePaid(pair.Python, pair.Go)...)
	if rules != nil {
		applyRules(&report, pair, rules)
	}
	for _, diff := range report.Diffs {
		if diff.Class != "internal" || diff.Label == "go_gap" || diff.Label == "" {
			report.GateCount = addCount(report.GateCount, diff.Count)
		}
	}
	for _, entry := range report.Findings {
		if entry.Label != "insufficient_evidence" {
			report.GateCount = addCount(report.GateCount, entry.Count)
		}
	}
	return report
}

func cleanPair(python, goRecords []Record, report *Report) Pair {
	policies := make(map[string]string)
	leftSide, rightSide := "python", "go"
	if len(python) > 0 && len(goRecords) > 0 && python[0].Envelope.Side == goRecords[0].Envelope.Side {
		leftSide, rightSide = python[0].Envelope.Side, python[0].Envelope.Side
	}
	py, pyOK := cleanStream(python, leftSide, policies)
	goSide, goOK := cleanStream(goRecords, rightSide, policies)
	if !pyOK || !goOK {
		report.InputError = true
		return Pair{}
	}
	left, leftFindings := Normalize(py)
	right, rightFindings := Normalize(goSide)
	report.Findings = append(report.Findings, leftFindings...)
	report.Findings = append(report.Findings, rightFindings...)
	report.Findings = append(report.Findings, writeFindings(left)...)
	report.Findings = append(report.Findings, writeFindings(right)...)
	report.Findings = append(report.Findings, firestoreRecordFindings(left, right)...)
	report.Findings = append(report.Findings, liveCoverage(left, right)...)
	return Pair{left, right}
}

func cleanStream(records []Record, side string, policies map[string]string) ([]Record, bool) {
	result := make([]Record, 0, len(records))
	for _, record := range records {
		data, err := marshalWire(prepareRecord(record))
		if err != nil {
			return nil, false
		}
		clean, err := Decode(data)
		if err != nil || clean.Envelope.Side != side {
			return nil, false
		}
		if policy, exists := policies[clean.Envelope.Case]; exists && policy != clean.Envelope.PolicyDigest {
			return nil, false
		}
		policies[clean.Envelope.Case] = clean.Envelope.PolicyDigest
		result = append(result, clean)
	}
	return result, true
}

func addCount(total, count int) int {
	count = max(1, count)
	if total > math.MaxInt-count {
		return math.MaxInt
	}
	return total + count
}

func writeFindings(records []Record) []Finding {
	findings := []Finding{}
	for _, record := range records {
		if number, ok := record.Evidence["unattributed_writes"].(json.Number); ok {
			count, err := strconv.Atoi(number.String())
			if err != nil || count > 0 {
				entry := finding(record, "/evidence/unattributed_writes", "unattributed_write")
				entry.Count = max(1, count)
				findings = append(findings, entry)
			}
		}
	}
	return findings
}

func streamIndex(records []Record) (map[recordAddress]map[string]any, bool) {
	index := make(map[recordAddress]map[string]any, len(records))
	for _, record := range records {
		address := addressFor(record)
		if _, exists := index[address]; exists {
			return nil, false
		}
		object, ok := comparedRecord(record)
		if !ok {
			return nil, false
		}
		index[address] = object
	}
	return index, true
}

func comparedRecord(record Record) (map[string]any, bool) {
	record.External = slices.DeleteFunc(slices.Clone(record.External), func(call External) bool { return isPaid(call.Op) })
	data, err := marshalWire(record)
	if err != nil {
		return nil, false
	}
	node, err := parseJSON(data)
	object, ok := node.(map[string]any)
	if err != nil || !ok {
		return nil, false
	}
	for _, name := range []string{"schema", "key", "envelope", "instant", "evidence"} {
		delete(object, name)
	}
	return object, true
}

func compareRecords(left, right map[recordAddress]map[string]any) []Diff {
	addresses := slices.Collect(maps.Keys(left))
	for address := range right {
		if _, ok := left[address]; !ok {
			addresses = append(addresses, address)
		}
	}
	slices.SortFunc(addresses, addressOrder)
	diffs := []Diff{}
	for _, address := range addresses {
		diffs = append(diffs, compareRecord(address, left[address], right[address])...)
	}
	return diffs
}

func compareRecord(address recordAddress, left, right map[string]any) []Diff {
	if left == nil {
		return missingRecord(address, right, "missing_in_python")
	}
	if right == nil {
		return missingRecord(address, left, "missing_in_go")
	}
	fields := []fieldDifference{}
	compareObject(&fields, "", left, right)
	diffs := make([]Diff, 0, len(fields))
	for _, field := range fields {
		diffs = append(diffs, recordDiff(address, field.path, field.kind))
	}
	return diffs
}

func missingRecord(address recordAddress, record map[string]any, kind string) []Diff {
	diffs := []Diff{recordDiff(address, "", kind)}
	if diffs[0].Class != "internal" {
		return diffs
	}
	fields := []fieldDifference{}
	compareObject(&fields, "", record, nil)
	for i := range fields {
		addStrictOmission(&diffs, address, record, fields[i].path, kind)
	}
	return diffs
}

func addStrictOmission(diffs *[]Diff, address recordAddress, record map[string]any, path, kind string) {
	if path == "/external" && hasExternal(record[path[1:]]) {
		*diffs = append(*diffs, recordDiff(address, path, kind))
		return
	}
	if path == "/edit" && record["edit"] == nil {
		return
	}
	if StrictClass(address.key.Boundary, path) != "" {
		*diffs = append(*diffs, recordDiff(address, path, kind))
		return
	}
	nested, ok := record[path[1:]].(map[string]any)
	if !ok {
		return
	}
	for _, key := range slices.Sorted(maps.Keys(nested)) {
		child := path + "/" + escapePointer(key)
		if StrictClass(address.key.Boundary, child) != "" {
			*diffs = append(*diffs, recordDiff(address, child, kind))
		}
	}
}

func hasExternal(value any) bool {
	entries, ok := value.([]any)
	return ok && len(entries) != 0
}

func addressOrder(left, right recordAddress) int {
	a, b := Record{Key: left.key}, Record{Key: right.key}
	a.Envelope.Case, b.Envelope.Case = left.caseName, right.caseName
	if order := compareOwner(a, b); order != 0 {
		return order
	}
	if order := sequenceOrder(a, b); order != 0 {
		return order
	}
	return cmp.Compare(a.Key.Subject.Kind, b.Key.Subject.Kind)
}

func recordDiff(address recordAddress, path, kind string) Diff {
	class := StrictClass(address.key.Boundary, path)
	if class == "" {
		class = "internal"
	}
	return Diff{
		Key: address.key, Case: address.caseName, Boundary: address.key.Boundary, Path: path,
		Kind: kind, Class: class, Label: "go_gap",
	}
}
