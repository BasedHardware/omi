package batchcompare

import (
	"errors"
	"maps"
	"math/bits"
	"slices"
	"time"
)

// RolloutEvidence is one engine's bounded replay of the same prepared eligible
// source units. An exporter must prove the local-to-canonical identity mapping.
type RolloutEvidence struct {
	ImplSHA           string                         `json:"impl_sha"`
	Units             map[string][]RolloutSettlement `json:"units"`
	Operations        []RolloutOperation             `json:"operations"`
	CostObservedUnits []string                       `json:"cost_observed_units"`
	Billed            *FirestoreOperations           `json:"billed"`
	Summaries         map[string][]RolloutSummary    `json:"summaries"`
}

// RolloutSettlement records a unit outcome for one attempt or custody epoch.
type RolloutSettlement struct {
	Outcome string    `json:"outcome"`
	At      time.Time `json:"at"`
}

// RolloutOperation has one replay receipt ID and zero, one or several
// distinct beneficiary units. Zero beneficiaries preserves residual billing.
type RolloutOperation struct {
	Receipt string   `json:"receipt"`
	Kind    string   `json:"kind"`
	Count   uint64   `json:"count"`
	Units   []string `json:"units"`
}

// RolloutSummary records the source, stored finish, and first durable summary clocks.
type RolloutSummary struct {
	CaptureEnd time.Time `json:"capture_end"`
	Finished   time.Time `json:"finished_at"`
	Durable    time.Time `json:"durable_at"`
}

// RolloutCosts counts billed Firestore operations.
type RolloutCosts struct {
	Reads  uint64 `json:"reads"`
	Writes uint64 `json:"writes"`
}

// RolloutSide contains one engine's aggregate replay evidence.
type RolloutSide struct {
	Completed           int          `json:"completed_units"`
	Failed              int          `json:"failed_units"`
	Open                int          `json:"open_units"`
	CompletedCost       RolloutCosts `json:"completed_cost"`
	FailedCost          RolloutCosts `json:"failed_cost"`
	OpenCost            RolloutCosts `json:"open_cost"`
	Unattributed        RolloutCosts `json:"unattributed_cost"`
	UnobservedUnitCosts int          `json:"unobserved_unit_costs"`
	Observed            RolloutCosts `json:"observed_cost"`
	Reconciled          bool         `json:"billed_totals_reconciled"`
	ReadsPerCompleted   *float64     `json:"reads_per_completed_unit"`
	WritesPerCompleted  *float64     `json:"writes_per_completed_unit"`
	Summaries           int          `json:"durable_summaries"`
	InvalidClocks       int          `json:"invalid_clocks"`
	Buckets             []uint64     `json:"closed_to_summary_cumulative_buckets"`
}

// RolloutReport compares matched aggregate evidence from both engines.
type RolloutReport struct {
	Python           RolloutSide `json:"python"`
	Go               RolloutSide `json:"go"`
	MatchedUnits     bool        `json:"matched_units"`
	MatchedCloses    bool        `json:"matched_closes"`
	CostQualified    bool        `json:"cost_evidence_complete"`
	LatencyQualified bool        `json:"latency_evidence_complete"`
	BucketSeconds    []int64     `json:"finite_bucket_seconds"`
}

// CompareRollout returns only aggregate evidence. The input receipts and
// correlation keys must remain on the worker.
func CompareRollout(python, goEvidence RolloutEvidence) (RolloutReport, error) {
	buckets := []int64{30, 60, 120, 180, 300, 600, 1800, 3600, 14400, 43200, 86400, 172800, 345600, 604800}
	p, pUnits, pCloses, err := summarizeRollout(python, buckets)
	if err != nil {
		return RolloutReport{}, err
	}
	g, gUnits, gCloses, err := summarizeRollout(goEvidence, buckets)
	if err != nil {
		return RolloutReport{}, err
	}

	matchedUnits := len(pUnits) > 0 && maps.Equal(pUnits, gUnits)
	matchedCloses := len(pCloses) > 0 && maps.EqualFunc(pCloses, gCloses, time.Time.Equal)
	costQualified := matchedUnits && p.Completed > 0 && p.Open == 0 && p.Reconciled && g.Reconciled &&
		p.UnobservedUnitCosts == 0 && g.UnobservedUnitCosts == 0 &&
		p.Unattributed == (RolloutCosts{}) && g.Unattributed == (RolloutCosts{})
	if costQualified {
		p.setCostRatios()
		g.setCostRatios()
	}
	return RolloutReport{
		Python: p, Go: g, MatchedUnits: matchedUnits, MatchedCloses: matchedCloses, CostQualified: costQualified,
		LatencyQualified: matchedCloses && p.InvalidClocks == 0 && g.InvalidClocks == 0 &&
			p.Summaries == len(pCloses) && g.Summaries == len(gCloses),
		BucketSeconds: buckets,
	}, nil
}

func (s *RolloutSide) setCostRatios() {
	s.ReadsPerCompleted = new(float64(s.CompletedCost.Reads) / float64(s.Completed))
	s.WritesPerCompleted = new(float64(s.CompletedCost.Writes) / float64(s.Completed))
}

func summarizeRollout(e RolloutEvidence, buckets []int64) (RolloutSide, map[string]string, map[string]time.Time, error) {
	side := RolloutSide{Buckets: make([]uint64, len(buckets)+1)}
	states := make(map[string]string, len(e.Units))
	for unit, receipts := range e.Units {
		if unit == "" {
			return side, nil, nil, errors.New("missing canonical unit key")
		}
		state, err := rolloutUnitState(receipts)
		if err != nil {
			return side, nil, nil, err
		}
		states[unit] = state
		switch state {
		case "settled":
			side.Completed++
		case "failed":
			side.Failed++
		default:
			side.Open++
		}
	}
	if err := side.account(e, states); err != nil {
		return side, nil, nil, err
	}
	closes, err := side.observeSummaries(e.Summaries, buckets)
	return side, states, closes, err
}

func (s *RolloutSide) observeSummaries(receipts map[string][]RolloutSummary, buckets []int64) (map[string]time.Time, error) {
	closes := make(map[string]time.Time, len(receipts))
	for key, summaries := range receipts {
		if key == "" {
			return nil, errors.New("missing canonical close key")
		}
		first := firstDurable(summaries)
		closes[key] = first.CaptureEnd
		if first.CaptureEnd.IsZero() || first.Durable.Before(first.CaptureEnd) || !first.Finished.Equal(first.CaptureEnd) {
			s.InvalidClocks++
			continue
		}
		s.Summaries++
		elapsed := first.Durable.Sub(first.CaptureEnd)
		bucket := len(buckets)
		for i, boundary := range buckets {
			if elapsed <= time.Duration(boundary)*time.Second {
				bucket = i
				break
			}
		}
		for i := bucket; i < len(s.Buckets); i++ {
			s.Buckets[i]++
		}
	}
	return closes, nil
}

func rolloutUnitState(receipts []RolloutSettlement) (string, error) {
	state := "open"
	for _, receipt := range receipts {
		if receipt.At.IsZero() {
			return "", errors.New("missing settlement receipt time")
		}
		switch receipt.Outcome {
		case "settled":
			state = "settled"
		case "failed":
			if state == "open" {
				state = "failed"
			}
		case "retry":
		default:
			return "", errors.New("unknown settlement outcome")
		}
	}
	return state, nil
}

func firstDurable(summaries []RolloutSummary) RolloutSummary {
	var first RolloutSummary
	for _, receipt := range summaries {
		if receipt.Durable.IsZero() {
			continue
		}
		if first.Durable.IsZero() || receipt.Durable.Before(first.Durable) {
			first = receipt
		} else if receipt.Durable.Equal(first.Durable) &&
			(!receipt.Finished.Equal(first.Finished) || !receipt.CaptureEnd.Equal(first.CaptureEnd)) {
			first.Finished = time.Time{} // Conflicting evidence for the same first commit.
			first.CaptureEnd = time.Time{}
		}
	}
	return first
}

func (s *RolloutSide) account(e RolloutEvidence, states map[string]string) error {
	witnessed := make(map[string]bool, len(e.CostObservedUnits))
	for _, unit := range e.CostObservedUnits {
		if _, known := states[unit]; !known {
			return errors.New("cost coverage witness is outside the declared unit population")
		}
		witnessed[unit] = true
	}
	s.UnobservedUnitCosts = len(states) - len(witnessed)
	seen := make(map[string]RolloutOperation, len(e.Operations))
	for _, op := range e.Operations {
		if op.Receipt == "" || op.Count == 0 || (op.Kind != "reads" && op.Kind != "writes") {
			return errors.New("invalid billed operation receipt")
		}
		op.Units = slices.Compact(slices.Sorted(slices.Values(op.Units)))
		if prior, ok := seen[op.Receipt]; ok {
			if prior.Count != op.Count || prior.Kind != op.Kind || !slices.Equal(prior.Units, op.Units) {
				return errors.New("conflicting billed operation receipts")
			}
			continue
		}
		seen[op.Receipt] = op
		if err := s.Observed.add(op.Kind, op.Count); err != nil {
			return err
		}
		if err := s.allocate(op, states); err != nil {
			return err
		}
	}
	s.Reconciled = e.Billed.complete() && *e.Billed.Reads == s.Observed.Reads && *e.Billed.Writes == s.Observed.Writes
	return nil
}

func (s *RolloutSide) allocate(op RolloutOperation, states map[string]string) error {
	if len(op.Units) == 0 {
		return s.Unattributed.add(op.Kind, op.Count)
	}
	n := uint64(len(op.Units))
	for i, unit := range op.Units {
		amount := op.Count / n
		if uint64(i) < op.Count%n {
			amount++
		}
		var dest *RolloutCosts
		switch states[unit] {
		case "settled":
			dest = &s.CompletedCost
		case "failed":
			dest = &s.FailedCost
		case "open":
			dest = &s.OpenCost
		default:
			// A partially known shared operation cannot qualify even if
			// the deterministic remainder assigns zero to this key.
			return errors.New("beneficiary is outside the declared unit population")
		}
		if err := dest.add(op.Kind, amount); err != nil {
			return err
		}
	}
	return nil
}

func (c *RolloutCosts) add(kind string, count uint64) error {
	total := &c.Reads
	if kind == "writes" {
		total = &c.Writes
	}
	sum, carry := bits.Add64(*total, count, 0)
	if carry != 0 {
		return errors.New("billed operation count overflow")
	}
	*total = sum
	return nil
}
