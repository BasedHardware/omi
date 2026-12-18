package batchcompare

import (
	"maps"
	"slices"
	"strings"
)

type ruleStatuses interface {
	Statuses() map[string]string
}

func applyRules(report *Report, pair Pair, rules RuleSet) {
	blocked := strictCases(report)
	annotated := rules.Apply(pair, slices.Clone(report.Diffs))
	counts := ruleCounts(rules)
	if len(annotated) != len(report.Diffs) {
		report.InputError = true
		return
	}
	for i, diff := range annotated {
		original := &report.Diffs[i]
		if !sameDifference(*original, diff) {
			report.InputError = true
			return
		}
		if original.Class == "internal" {
			addAnnotation(original, diff, blocked[original.Case], counts)
		}
	}
	for _, id := range slices.Sorted(maps.Keys(counts)) {
		report.Rules = append(report.Rules, counts[id])
	}
}

func ruleCounts(rules RuleSet) map[string]RuleCount {
	counts := make(map[string]RuleCount)
	if named, ok := rules.(ruleStatuses); ok {
		for id, status := range named.Statuses() {
			counts[id] = RuleCount{ID: id, Status: status}
		}
	}
	return counts
}

func strictCases(report *Report) map[string]bool {
	blocked := make(map[string]bool)
	for _, diff := range report.Diffs {
		if diff.Class != "internal" {
			blocked[diff.Case] = true
		}
	}
	// Findings are value-free and do not identify a case. A corrupted binding,
	// clock, or attribution therefore prevents all approvals in this report.
	for _, finding := range report.Findings {
		if finding.Label != "insufficient_evidence" {
			for _, diff := range report.Diffs {
				blocked[diff.Case] = true
			}
			break
		}
	}
	return blocked
}

func sameDifference(a, b Diff) bool {
	return a.Key == b.Key && a.Case == b.Case && a.Boundary == b.Boundary &&
		a.Path == b.Path && a.Kind == b.Kind && a.Class == b.Class && a.Count == b.Count
}

func addAnnotation(original *Diff, diff Diff, blocked bool, counts map[string]RuleCount) {
	for _, id := range diff.RefusedRules {
		incrementRule(counts, id, false)
	}
	if diff.RuleID == "" {
		return
	}
	if blocked {
		incrementRule(counts, diff.RuleID, false)
		return
	}
	count := counts[diff.RuleID]
	switch {
	case count.Status == "Proposed" && validRuleLabel(diff.WhatIf, diff.RuleID):
		original.WhatIf, original.RuleID = diff.WhatIf, diff.RuleID
	case count.Status == "Approved" && validRuleLabel(diff.Label, diff.RuleID):
		original.Label, original.RuleID = diff.Label, diff.RuleID
	default:
		return
	}
	incrementRule(counts, diff.RuleID, true)
}

func validRuleLabel(label, id string) bool {
	prefix, suffix, ok := strings.Cut(label, ":")
	return ok && suffix == id && oneOf("by_design python_bug", prefix)
}

func incrementRule(counts map[string]RuleCount, id string, explained bool) {
	count, ok := counts[id]
	if !ok {
		return
	}
	if explained {
		count.Explained++
	} else {
		count.Refused++
	}
	counts[id] = count
}
