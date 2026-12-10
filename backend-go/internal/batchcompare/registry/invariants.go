package registry

import (
	"encoding/json"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/batchcompare"
)

const (
	exclusiveFairLeases Invariant = "ExclusiveFairLeases"
	fencedTakeover      Invariant = "FencedTakeover"
	durableChain        Invariant = "DurableChain"
	singleProjection    Invariant = "SingleProjection"
	gapFreeChain        Invariant = "GapFreeChain"
	atomicReadiness     Invariant = "AtomicReadiness"
	emptyErasureScope   Invariant = "EmptyErasureScope"
	stableEffects       Invariant = "StableEffects"
	attemptsAndTerminal Invariant = "AttemptsAndTerminal"
	uploadCoverage      Invariant = "UploadCoverage"
	provenSilence       Invariant = "ProvenSilence"
	fundedRelease       Invariant = "FundedRelease"
	revocationRefused   Invariant = "RevocationRefused"
)

func knownInvariant(invariant Invariant) bool {
	switch invariant {
	case StrictCheckpointsEqual:
		return false // This invariant is required exactly once, as the first entry.
	case exclusiveFairLeases, fencedTakeover, durableChain, singleProjection, gapFreeChain, atomicReadiness,
		emptyErasureScope, stableEffects, attemptsAndTerminal, uploadCoverage, provenSilence, fundedRelease, revocationRefused:
		return true
	default:
		return false
	}
}

func checkInvariants(rule Rule, seen observations) bool {
	for _, invariant := range rule.Invariants {
		if !invariantHolds(invariant, seen) {
			return false
		}
	}
	return true
}

func invariantHolds(invariant Invariant, seen observations) bool {
	switch invariant {
	case StrictCheckpointsEqual:
		return true // Evaluated over the entire case before a candidate is annotated.
	case attemptsAndTerminal:
		return attemptsEqual(seen) && finalDispositionEqual(seen)
	case fencedTakeover:
		return finalDispositionEqual(seen) && witnessed(seen.goRows, invariant)
	case provenSilence:
		return sameSilentAudio(seen) && witnessed(seen.pyRows, invariant)
	case emptyErasureScope:
		return erasedScope(seen.goRows)
	case revocationRefused:
		return seen.goSide.Disposition == "refused" && witnessed(seen.pyRows, invariant)
	case exclusiveFairLeases, durableChain, singleProjection, gapFreeChain, atomicReadiness, stableEffects,
		uploadCoverage, fundedRelease:
		return witnessed(seen.goRows, invariant)
	default:
		return false
	}
}

// A recorder emits these exact scenario assertions under its own side-local
// evidence. A missing or negative proof never authorizes an annotation.
func witnessed(rows []batchcompare.Record, invariant Invariant) bool {
	return slices.ContainsFunc(rows, func(row batchcompare.Record) bool {
		return sideEvidence(row)[string(invariant)] == true
	}) && !slices.ContainsFunc(rows, func(row batchcompare.Record) bool {
		value, emitted := sideEvidence(row)[string(invariant)]
		return emitted && value != true
	})
}

func sideEvidence(row batchcompare.Record) map[string]any {
	bag, ok := row.Evidence[row.Envelope.Side].(map[string]any)
	if !ok {
		return nil
	}
	return bag
}

func attemptsEqual(seen observations) bool {
	left, leftOK := seen.python.Shared["attempt"].(json.Number)
	right, rightOK := seen.goSide.Shared["attempt"].(json.Number)
	return leftOK && rightOK && left == right && slices.Equal(leaseAttempts(seen.pyRows), leaseAttempts(seen.goRows))
}

func leaseAttempts(rows []batchcompare.Record) []json.Number {
	attempts := []json.Number{}
	for _, row := range rows {
		if row.Key.Boundary == "lease" {
			attempt, ok := row.Shared["attempt"].(json.Number)
			if ok {
				attempts = append(attempts, attempt)
			}
		}
	}
	return attempts
}

func finalDispositionEqual(seen observations) bool {
	left, right := terminal(seen.pyRows), terminal(seen.goRows)
	return left != "" && left == right
}

func terminal(rows []batchcompare.Record) string {
	var latest batchcompare.Record
	for _, row := range rows {
		if terminalBoundary(row.Key.Boundary) && (latest.Schema == "" || row.Key.Seq > latest.Key.Seq) {
			latest = row
		}
	}
	return latest.Disposition
}

func terminalBoundary(boundary string) bool {
	switch boundary {
	case "complete", "quarantine", "dead_letter", "expire":
		return true
	default:
		return false
	}
}

func sameSilentAudio(seen observations) bool {
	for _, left := range seen.pyRows {
		if left.Digest["audio"] == "" || left.Shared["measured_s"] != "0.000" {
			continue
		}
		for _, right := range seen.goRows {
			if right.Digest["audio"] == left.Digest["audio"] && right.Shared["measured_s"] == "0.000" {
				return true
			}
		}
	}
	return false
}

func erasedScope(rows []batchcompare.Record) bool {
	return slices.ContainsFunc(rows, func(row batchcompare.Record) bool {
		proof := sideEvidence(row)
		return proof["remaining_rows"] == json.Number("0") && proof["remaining_objects"] == json.Number("0")
	}) && !slices.ContainsFunc(rows, func(row batchcompare.Record) bool {
		proof := sideEvidence(row)
		return nonzeroEvidence(proof, "remaining_rows") || nonzeroEvidence(proof, "remaining_objects")
	})
}

func nonzeroEvidence(proof map[string]any, name string) bool {
	value, exists := proof[name]
	return exists && value != json.Number("0")
}
