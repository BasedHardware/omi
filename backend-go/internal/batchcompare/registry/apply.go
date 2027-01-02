package registry

import (
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/batchcompare"
)

type address struct {
	caseName string
	key      batchcompare.Key
}

type subjectAddress struct {
	caseName, owner string
	subject         batchcompare.Subject
}

type pairIndex struct {
	python, goSide map[address]batchcompare.Record
	pySubject      map[subjectAddress][]batchcompare.Record
	goSubject      map[subjectAddress][]batchcompare.Record
}

func indexPair(pair batchcompare.Pair) pairIndex {
	index := pairIndex{
		python: make(map[address]batchcompare.Record), goSide: make(map[address]batchcompare.Record),
		pySubject: make(map[subjectAddress][]batchcompare.Record), goSubject: make(map[subjectAddress][]batchcompare.Record),
	}
	indexStream(pair.Python, index.python, index.pySubject)
	indexStream(pair.Go, index.goSide, index.goSubject)
	return index
}

func indexStream(records []batchcompare.Record, byKey map[address]batchcompare.Record, bySubject map[subjectAddress][]batchcompare.Record) {
	for _, record := range records {
		byKey[address{record.Envelope.Case, record.Key}] = record
		key := subjectAddress{record.Envelope.Case, record.Key.Owner, record.Key.Subject}
		bySubject[key] = append(bySubject[key], record)
	}
}

type observations struct {
	python, goSide batchcompare.Record
	pyRows, goRows []batchcompare.Record
}

func (index pairIndex) observe(diff batchcompare.Diff) observations {
	row := address{diff.Case, diff.Key}
	subject := subjectAddress{diff.Case, diff.Key.Owner, diff.Key.Subject}
	return observations{
		python: index.python[row], goSide: index.goSide[row],
		pyRows: index.pySubject[subject], goRows: index.goSubject[subject],
	}
}

// Apply annotates eligible internal differences. Strict differences are left
// intact and invalidate explanations anywhere in their replay case.
func (registry Registry) Apply(pair batchcompare.Pair, diffs []batchcompare.Diff) []batchcompare.Diff {
	index := indexPair(pair)
	blocked := make(map[string]bool)
	for _, diff := range diffs {
		if diff.Class != "internal" {
			blocked[diff.Case] = true
		}
	}
	for i, diff := range diffs {
		if diff.Class == "internal" {
			diffs[i] = registry.annotate(diff, index.observe(diff), blocked[diff.Case])
		}
	}
	return diffs
}

func (registry Registry) annotate(diff batchcompare.Diff, seen observations, strictMismatch bool) batchcompare.Diff {
	for _, rule := range registry.rules {
		status := Status(registry.status[rule.ID])
		if status == Revoked || (status == Proposed && !registry.whatIf) || !matches(rule, diff, seen) {
			continue
		}
		if strictMismatch || !sameHandoff(seen) || !checkInvariants(rule, seen) {
			diff.RefusedRules = append(diff.RefusedRules, rule.ID)
			continue
		}
		if diff.RuleID == "" {
			diff = annotateLabel(diff, rule, status)
		}
	}
	return diff
}

func matches(rule Rule, diff batchcompare.Diff, seen observations) bool {
	if rule.Scope == ReplayOnly && diff.Case == "live" {
		return false
	}
	return slices.ContainsFunc(rule.Match, func(match Match) bool {
		if diff.Boundary != match.Boundary || diff.Path != match.Path {
			return false
		}
		switch match.Side {
		case PythonOnly:
			return diff.Kind == "missing_in_go" && matchesReason(match, seen.python)
		case GoOnly:
			return diff.Kind == "missing_in_python" && matchesReason(match, seen.goSide)
		case Both:
			return diff.Kind == "different_value" && matchesReason(match, seen.python) && matchesReason(match, seen.goSide)
		default:
			return false
		}
	})
}

func matchesReason(match Match, record batchcompare.Record) bool {
	return match.Reason == "" || (record.Reason != nil && *record.Reason == match.Reason)
}

func annotateLabel(diff batchcompare.Diff, rule Rule, status Status) batchcompare.Diff {
	prefix := "by_design:"
	if rule.Class == PythonBug {
		prefix = "python_bug:"
	}
	diff.RuleID = rule.ID
	if status == Approved {
		diff.Label = prefix + rule.ID
	} else {
		diff.WhatIf = prefix + rule.ID
	}
	return diff
}

func sameHandoff(seen observations) bool {
	left, right := handoff(seen.pyRows), handoff(seen.goRows)
	if seen.python.Schema != "" && handoff([]batchcompare.Record{seen.python}) != left {
		return false
	}
	if seen.goSide.Schema != "" && handoff([]batchcompare.Record{seen.goSide}) != right {
		return false
	}
	return left != "" && left == right
}

func handoff(records []batchcompare.Record) string {
	first := ""
	for _, record := range records {
		bag, ok := record.Evidence["provenance"].(map[string]any)
		if !ok || bag["engine"] != "go" || bag["complete"] != true {
			return ""
		}
		epoch, ok := bag["handoff"].(string)
		if !ok || (first != "" && epoch != first) {
			return ""
		}
		first = epoch
	}
	return first
}
