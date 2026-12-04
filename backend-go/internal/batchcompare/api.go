package batchcompare

import (
	"crypto/hkdf"
	"crypto/sha256"
)

// Pair holds the two normalized streams for invariant checks.
type Pair struct {
	Python []Record
	Go     []Record
}

// Diff is one value-free difference. Key is available in-process for rule
// matching and is deliberately excluded from reports.
type Diff struct {
	Key      Key    `json:"-"`
	Case     string `json:"-"`
	Boundary string `json:"boundary,omitempty"`
	Path     string `json:"path"`
	Kind     string `json:"kind"`
	Class    string `json:"class"`
	Label    string `json:"label"`
	WhatIf   string `json:"what_if,omitempty"`
	RuleID   string `json:"rule_id,omitempty"`
}

// Finding is a side-specific validation or evidence failure.
type Finding struct {
	Side     string `json:"side,omitempty"`
	Boundary string `json:"boundary,omitempty"`
	Path     string `json:"path,omitempty"`
	Label    string `json:"label"`
}

// RuleCount gives the result of evaluating one named rule.
type RuleCount struct {
	ID        string `json:"id"`
	Status    string `json:"status"`
	Explained int    `json:"explained"`
	Refused   int    `json:"refused"`
}

// Report contains comparison results without record values.
type Report struct {
	Diffs                     []Diff      `json:"diffs"`
	Findings                  []Finding   `json:"findings"`
	Rules                     []RuleCount `json:"rules,omitempty"`
	GateCount                 int         `json:"gate_count"`
	InputError                bool        `json:"input_error"`
	ComparatorAttributedShare *float64    `json:"comparator_attributed_share"`
}

// RuleSet can explain eligible differences after strict comparison.
type RuleSet interface {
	Apply(pair Pair, diffs []Diff) []Diff
}

// NoRules leaves differences unexplained.
type NoRules struct{}

// Apply returns the supplied differences unchanged.
func (NoRules) Apply(_ Pair, diffs []Diff) []Diff { return diffs }

// OwnerDigestKey derives the per-owner batch digest key. A valid SHA-256 HKDF
// can always derive the requested 32 bytes.
func OwnerDigestKey(secret []byte, owner string) []byte {
	key, err := hkdf.Key(sha256.New, secret, []byte(owner), "omi-batch-shadow-digest-v1", sha256.Size)
	if err != nil {
		return nil
	}
	return key
}

// Normalize orders the stream and canonicalizes issued token identities.
func Normalize(records []Record) ([]Record, []Finding) {
	// CLEANUP-NOTE: Contract stub, replaced by the comparator core.
	return records, nil
}

// Compare checks the two decision streams and applies eligible named rules.
func Compare(_, _ []Record, _ RuleSet) Report {
	// CLEANUP-NOTE: Contract stub, replaced by the comparator core.
	return Report{InputError: true}
}
