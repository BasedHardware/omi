package main

import (
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
)

func comparatorMutations() []comparatorMutation {
	return []comparatorMutation{
		{ID: "drop-write", Expect: kindMissing}, {ID: "add-write", Expect: kindExtra},
		{ID: "duplicate-paid-effect", Expect: kindEffectDuplicated}, {ID: "reorder-effects", Expect: kindEffectOrder},
		{ID: "change-status", Expect: kindStatus}, {ID: "missing-to-null", Expect: kindExtra},
		{ID: "double-read-count", Expect: kindCostReads}, {ID: "remove-fence-refusal", Expect: kindStatus},
		{ID: "drop-set-member", Expect: kindMissing}, {ID: "change-go-only-header", Expect: kindValue},
		{ID: "malform-generated-id", Expect: kindValue},
	}
}

func TestSelftestDetectsEveryMutationOnTheSyntheticCases(t *testing.T) {
	t.Parallel()
	counts, missed := selftest(syntheticCases(), comparatorMutations())
	if len(missed) != 0 {
		t.Fatalf("missed: %v", missed)
	}
	for _, m := range comparatorMutations() {
		if c := counts[m.ID]; c.applied == 0 || c.applied != c.detected {
			t.Errorf("%s: applied=%d detected=%d; the synthetic cases must exercise every mutation", m.ID, c.applied, c.detected)
		}
	}
}

func TestSelftestReportsAMutationTheComparatorWouldMiss(t *testing.T) {
	t.Parallel()
	// A mutation filed under the wrong kind stands in for a comparator that lost a check:
	// the selftest must say so instead of counting it as detected.
	wrong := []comparatorMutation{{ID: "change-status", Expect: kindCostReads}}
	counts, missed := selftest(syntheticCases(), wrong)
	if len(missed) != len(syntheticCases()) || counts["change-status"].detected != 0 {
		t.Fatalf("missed=%v detected=%d, want every case missed", missed, counts["change-status"].detected)
	}
}

func TestSelftestLeavesTheRecordedCaseUntouched(t *testing.T) {
	t.Parallel()
	cases := syntheticCases()
	before := show(cases[0].Then.FirestoreAfter) + show(cases[0].Then.Effects)
	if _, missed := selftest(cases, comparatorMutations()); len(missed) != 0 {
		t.Fatal(missed)
	}
	if after := show(cases[0].Then.FirestoreAfter) + show(cases[0].Then.Effects); after != before {
		t.Errorf("a mutation changed the case itself:\n%s\n%s", before, after)
	}
}

func TestLoadMutationsRefusesAListThatDoesNotMatchTheCode(t *testing.T) {
	t.Parallel()
	root := t.TempDir()
	file := filepath.Join(root, "backend-go", "parity", "mutations.json")
	if err := os.MkdirAll(filepath.Dir(file), 0o755); err != nil {
		t.Fatal(err)
	}
	for name, body := range map[string]string{
		"unknown": `{"version":1,"comparator":[{"id":"invent-a-rule","expect":"value"}]}`,
		"partial": `{"version":1,"comparator":[{"id":"drop-write","expect":"missing"}]}`,
	} {
		if err := os.WriteFile(file, []byte(body), 0o600); err != nil {
			t.Fatal(err)
		}
		if _, err := loadMutations(tree{root: root}); err == nil {
			t.Errorf("%s list was accepted", name)
		}
	}
}

func TestCommittedMutationListMatchesTheCode(t *testing.T) {
	t.Parallel()
	tr, err := findTree(".")
	if err != nil {
		t.Fatal(err)
	}
	mutations, err := loadMutations(tr)
	if err != nil {
		t.Fatal(err)
	}
	if _, missed := selftest(syntheticCases(), mutations); len(missed) != 0 {
		t.Errorf("parity/mutations.json: %v", missed)
	}
	if rulesErr := checkRules(tr); rulesErr != nil {
		t.Error(rulesErr)
	}
	data, err := os.ReadFile(tr.goPath("parity/mutations.json"))
	if err != nil {
		t.Fatal(err)
	}
	var file struct {
		Code struct {
			KillThreshold float64 `json:"kill_threshold"`
		} `json:"code"`
	}
	if err = json.Unmarshal(data, &file); err != nil || file.Code.KillThreshold != mutantKillThreshold {
		t.Errorf("parity/mutations.json kill_threshold = %v (%v), the runner enforces %v", file.Code.KillThreshold, err, mutantKillThreshold)
	}
}

func TestMutantTallyPassesOnlyWithEveryMustKillKilledAndTheRateMet(t *testing.T) {
	t.Parallel()
	mutantOf := func(outcome string, mustKill bool) mutantResult {
		return mutantResult{File: "a.go", Line: 3, Operator: "delete-port-call", MustKill: mustKill, Class: "deleted-fenced-write", Outcome: outcome}
	}
	tallyOf := func(results ...mutantResult) *mutantTally {
		tally := &mutantTally{}
		for _, r := range results {
			tally.record(r)
		}
		return tally
	}
	killed, survived := mutantOf("killed", false), mutantOf("survived", false)
	if !tallyOf(killed, killed, killed, killed, survived).passes() {
		t.Error("4 of 5 killed is 80% and must pass")
	}
	if tallyOf(killed, killed, killed, survived, survived).passes() {
		t.Error("3 of 5 killed passed")
	}
	mustKillSurvivor := tallyOf(killed, killed, killed, killed, killed, killed, killed, killed, killed, mutantOf("survived", true))
	if mustKillSurvivor.passes() || len(mustKillSurvivor.MustKill) != 1 {
		t.Errorf("a surviving must-kill mutant passed at 90%%: %+v", mustKillSurvivor.MustKill)
	}
	if (&mutantTally{Unbuilt: 3}).passes() {
		t.Error("a run in which no mutant built passed")
	}
	if label := mutantOf("survived", true).label(); label != "a.go:3 delete-port-call must-kill:deleted-fenced-write" {
		t.Errorf("label = %q", label)
	}
}
