// Package registry evaluates digest-bound exceptions for internal batch parity.
package registry

import (
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"maps"
	"regexp"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batchcompare"
)

// Cap is a fixed comparator capability.
type Cap string

// Capabilities available to registry entries.
const (
	OmitInternal     Cap = "OmitInternal"     // One side omits an internal decision or field.
	InternalDuration Cap = "InternalDuration" // An internal duration differs.
	Regrain          Cap = "Regrain"          // Unit sizing differs, subject to upload evidence and strict parity.
	PaidReduction    Cap = "PaidReduction"    // Candidate internal silence difference, subject to strict parity.
)

// Status is the recorded approval state.
type Status string

// Approval states available to registry entries.
const (
	Proposed Status = "Proposed" // What-if only.
	Approved Status = "Approved" // Applies if the normative digest is current.
	Revoked  Status = "Revoked"  // Excluded from consideration.
)

// Direction selects the side on which a matching internal observation exists.
type Direction string

// Directions a match may require.
const (
	PythonOnly Direction = "PythonOnly"
	GoOnly     Direction = "GoOnly"
	Both       Direction = "Both"
)

// Class is the kind of named difference.
type Class string

// Classes of named rules.
const (
	InternalDivergence Class = "InternalDivergence"
	PythonBug          Class = "PythonBug"
)

// Scope limits the rule to replay or replay plus shadow.
type Scope string

// Available replay and shadow scopes.
const (
	ReplayOnly      Scope = "ReplayOnly"
	ReplayAndShadow Scope = "ReplayAndShadow"
)

// Invariant names one of the approved forms of supporting evidence.
type Invariant string

// StrictCheckpointsEqual requires every strict class to agree in the case.
const StrictCheckpointsEqual Invariant = "StrictCheckpointsEqual"

// Match selects an exact boundary, optional reason, exact pointer, and direction.
type Match struct {
	Boundary string    `json:"boundary"`
	Path     string    `json:"path"`
	Side     Direction `json:"side"`
	Reason   string    `json:"reason"`
}

// Approval binds David's decision to the normative digest.
type Approval struct {
	Status           Status
	By, At, Evidence string
	Digest, Ruling   string
}

// Tests names the synthetic fixtures and replay corpus cases for a rule.
type Tests struct {
	Positive string
	Negative []string
	Corpus   []string
}

// Rule is one proposed, approved or revoked divergence.
type Rule struct {
	ID         string
	Name       string
	Class      Class
	Caps       []Cap
	Contract   []string
	Python     []string
	Go         string
	Match      []Match
	Invariants []Invariant
	Scope      Scope
	Tests      Tests
	Approval   Approval
}

type normative struct {
	ID         string      `json:"id"`
	Name       string      `json:"name"`
	Class      Class       `json:"class"`
	Caps       []Cap       `json:"caps"`
	Contract   []string    `json:"contract"`
	Match      []Match     `json:"match"`
	Invariants []Invariant `json:"invariants"`
	Scope      Scope       `json:"scope"`
}

// Digest returns the SHA-256 of the JCS-encoded normative fields.
func Digest(rule Rule) (string, error) {
	data, err := batchcompare.CanonicalJSON(normative{
		rule.ID, rule.Name, rule.Class, rule.Caps, rule.Contract, rule.Match, rule.Invariants, rule.Scope,
	})
	if err != nil {
		return "", err
	}
	sum := sha256.Sum256(data)
	return hex.EncodeToString(sum[:]), nil
}

// ErrInvalidRule identifies an invalid definition or unsafe match.
var ErrInvalidRule = errors.New("invalid batch comparator rule")

// Registry holds validated rules and their effective approval states.
type Registry struct {
	rules  []Rule
	status map[string]string
	whatIf bool
}

// Load validates a rule set. Digest drift makes an approval proposed again.
func Load(rules []Rule, whatIf bool) (Registry, error) {
	result := Registry{rules: make([]Rule, 0, len(rules)), status: make(map[string]string), whatIf: whatIf}
	for _, rule := range rules {
		if !validRule(rule) || result.status[rule.ID] != "" {
			return Registry{}, ErrInvalidRule
		}
		status, err := effectiveStatus(rule)
		if err != nil {
			return Registry{}, err
		}
		result.status[rule.ID] = string(status)
		result.rules = append(result.rules, cloneRule(rule))
	}
	slices.SortFunc(result.rules, func(a, b Rule) int { return strings.Compare(a.ID, b.ID) })
	return result, nil
}

func cloneRule(rule Rule) Rule {
	rule.Caps = slices.Clone(rule.Caps)
	rule.Contract = slices.Clone(rule.Contract)
	rule.Match = slices.Clone(rule.Match)
	rule.Invariants = slices.Clone(rule.Invariants)
	return rule
}

func validRule(rule Rule) bool {
	ruleID := regexp.MustCompile(`^(GB|PB)-[0-9]{2}$`)
	if !ruleID.MatchString(rule.ID) || rule.Name == "" || len(rule.Contract) == 0 || len(rule.Match) == 0 ||
		(rule.Class != InternalDivergence && rule.Class != PythonBug) || (rule.Scope != ReplayOnly && rule.Scope != ReplayAndShadow) {
		return false
	}
	if !uniqueCaps(rule.Caps) || !validInvariants(rule.Invariants) {
		return false
	}
	return !slices.ContainsFunc(rule.Match, func(match Match) bool { return !validMatch(rule, match) })
}

func uniqueCaps(caps []Cap) bool {
	if len(caps) == 0 {
		return false
	}
	seen := make(map[Cap]bool)
	for _, capability := range caps {
		switch capability {
		case OmitInternal, InternalDuration, Regrain, PaidReduction:
			if seen[capability] {
				return false
			}
			seen[capability] = true
		default:
			return false
		}
	}
	return true
}

func validInvariants(invariants []Invariant) bool {
	if len(invariants) < 2 || invariants[0] != StrictCheckpointsEqual {
		return false
	}
	return !slices.ContainsFunc(invariants[1:], func(invariant Invariant) bool { return !knownInvariant(invariant) })
}

func validMatch(rule Rule, match Match) bool {
	if !batchcompare.InternalMatchPath(match.Boundary, match.Path) {
		return false
	}
	if match.Side == Both {
		return slices.Contains(rule.Caps, InternalDuration) && strings.HasPrefix(match.Path, "/duration/")
	}
	return (match.Side == PythonOnly || match.Side == GoOnly) &&
		(match.Path != "" || match.Reason != "") &&
		(slices.Contains(rule.Caps, OmitInternal) || slices.Contains(rule.Caps, Regrain) || slices.Contains(rule.Caps, PaidReduction))
}

func effectiveStatus(rule Rule) (Status, error) {
	approval := rule.Approval
	switch approval.Status {
	case Proposed, Revoked:
		return approval.Status, nil
	case Approved:
		if !validApproval(approval) {
			return "", ErrInvalidRule
		}
		digest, err := Digest(rule)
		if err != nil {
			return "", err
		}
		if digest != approval.Digest {
			return Proposed, nil
		}
		return Approved, nil
	default:
		return "", ErrInvalidRule
	}
}

func validApproval(approval Approval) bool {
	_, err := time.Parse(time.RFC3339, approval.At)
	ruling := regexp.MustCompile(`^R-[0-9]{8}-[0-9]{2}$`)
	evidence := regexp.MustCompile(`^ev-[a-z0-9]+$`)
	return approval.By == "David Zhang" && err == nil && ruling.MatchString(approval.Ruling) &&
		evidence.MatchString(approval.Evidence) && len(approval.Digest) == sha256.Size*2
}

// Statuses returns the report statuses with digest drift already applied.
func (registry Registry) Statuses() map[string]string {
	return maps.Clone(registry.status)
}

// ProposedRules returns the definitions for David's first replay review.
func ProposedRules() []Rule {
	return []Rule{gb01(), gb02(), gb03(), gb04(), gb05(), gb06(), gb07(), gb08(), gb09(), gb10(), gb11(), pb01(), pb02()}
}
