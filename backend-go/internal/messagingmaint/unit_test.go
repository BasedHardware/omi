package messagingmaint_test

import (
	"encoding/json"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/messagingmaint"
	"github.com/BasedHardware/omi/backend-go/internal/messagingmaint/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func instant(t *testing.T, text string) time.Time {
	t.Helper()
	parsed, err := time.Parse(time.RFC3339, text)
	if err != nil {
		t.Fatal(err)
	}
	return parsed
}

// kept is a tally's kept counts: one row for each disposition given.
func kept(dispositions ...messagingmaint.Disposition) map[messagingmaint.Disposition]int {
	out := make(map[messagingmaint.Disposition]int, len(dispositions))
	for _, disposition := range dispositions {
		out[disposition]++
	}
	return out
}

func TestTickIsTheUTCHourSoARetryInTheSameHourIsTheSameJob(t *testing.T) {
	t.Parallel()
	first := messagingmaint.TickAt(instant(t, "2026-12-10T21:17:00Z"))
	retry := messagingmaint.TickAt(instant(t, "2026-12-10T21:58:59Z"))
	elsewhere := messagingmaint.TickAt(instant(t, "2026-12-10T13:17:00-08:00"))
	next := messagingmaint.TickAt(instant(t, "2026-12-10T22:00:00Z"))
	if first.String() != "2026-12-10T21Z" || messagingmaint.Key(first) != "messaging_cleanup:2026-12-10T21Z" {
		t.Fatalf("tick %q, key %q", first, messagingmaint.Key(first))
	}
	if messagingmaint.Key(retry) != messagingmaint.Key(first) || messagingmaint.Key(elsewhere) != messagingmaint.Key(first) {
		t.Fatalf("same hour, different keys: %q %q %q", messagingmaint.Key(first), messagingmaint.Key(retry), messagingmaint.Key(elsewhere))
	}
	if messagingmaint.Key(next) == messagingmaint.Key(first) {
		t.Fatal("the next hour must be a new job")
	}
}

func TestNewJobPutsEveryTickInOneOrderedLaneStartingAtProofs(t *testing.T) {
	t.Parallel()
	tick := messagingmaint.TickAt(instant(t, "2026-12-10T21:17:00Z"))
	job, err := messagingmaint.NewJob(tick)
	if err != nil {
		t.Fatal(err)
	}
	if job.Tenant != messagingmaint.Tenant || job.Kind != messagingmaint.Kind || job.Format != messagingmaint.Format {
		t.Fatalf("job identity: %+v", job)
	}
	if job.OrderKey == nil || *job.OrderKey != messagingmaint.Kind || !job.OrderAt.Equal(instant(t, "2026-12-10T21:00:00Z")) {
		t.Fatalf("lane: key %v at %v", job.OrderKey, job.OrderAt)
	}
	if job.Step != string(messagingmaint.PassProofs) || job.Subject != "2026-12-10T21Z" {
		t.Fatalf("step %q subject %q", job.Step, job.Subject)
	}
	back, err := messagingmaint.Input(job.Meta)
	if err != nil || back != tick {
		t.Fatalf("Input(%s) = %v, %v", job.Meta, back, err)
	}
	if _, err := messagingmaint.NewJob(messagingmaint.Tick{}); err == nil {
		t.Fatal("a zero tick must not become a job")
	}
}

func TestInputRejectsAnythingButATick(t *testing.T) {
	t.Parallel()
	for _, meta := range []string{``, `null`, `{}`, `{"tick":""}`, `{"tick":"yesterday"}`, `[]`, `{"tick":"2026-12-10T21:17:00Z"}`} {
		if _, err := messagingmaint.Input(json.RawMessage(meta)); err == nil {
			t.Errorf("Input(%q) accepted", meta)
		}
	}
}

func TestDeclarationListsEveryPassAsAStepAndTheAdaptersCauses(t *testing.T) {
	t.Parallel()
	kind := messagingmaint.Declaration("store_down")
	for _, pass := range messagingmaint.Passes() {
		if !slices.Contains(kind.Steps, string(pass)) {
			t.Errorf("step %q is not declared", pass)
		}
	}
	if !slices.Contains(kind.Steps, messagingmaint.StepSwept) || len(kind.Steps) != 5 {
		t.Errorf("steps = %v", kind.Steps)
	}
	for _, cause := range []string{"store_down", string(messagingmaint.CauseInputUnreadable), string(messagingmaint.CauseStepFailed)} {
		if !slices.ContainsFunc(kind.Causes, func(c queue.Cause) bool { return string(c) == cause }) {
			t.Errorf("cause %q is not declared", cause)
		}
	}
	if kind.PaidProcessing {
		t.Error("the cleanup pays for nothing")
	}
}

func TestDecideAppliesThePassRuleToTheScannedFacts(t *testing.T) {
	t.Parallel()
	now := instant(t, "2026-12-10T21:17:00Z")
	cutoff := now.Add(-30 * 24 * time.Hour)
	cut := messagingmaint.Cut{Now: now, Cutoff: cutoff}
	old := cutoff.Add(-time.Hour)
	cases := map[string]struct {
		candidate messagingmaint.Candidate
		want      rules.Verdict
		owner     string
	}{
		"an expired proof is removed for the account it names": {
			messagingmaint.Candidate{Pass: messagingmaint.PassProofs, Path: "channel_link_proofs/p", At: now, Owner: "uid-test-a"}, rules.Remove, "uid-test-a"},
		"a proof is measured against now, not the cutoff": {
			messagingmaint.Candidate{Pass: messagingmaint.PassProofs, Path: "channel_link_proofs/p", At: now.Add(time.Second), Owner: "uid-test-a"}, rules.KeepRecent, "uid-test-a"},
		"a silent unknown identity is removed and has no owner": {
			messagingmaint.Candidate{Pass: messagingmaint.PassIdentities, Path: "channel_identities/i", At: old}, rules.Remove, ""},
		"an identity is measured against the cutoff, not now": {
			messagingmaint.Candidate{Pass: messagingmaint.PassIdentities, Path: "channel_identities/i", At: cutoff.Add(time.Second)}, rules.KeepRecent, ""},
		"a linked identity is kept without asking the store": {
			messagingmaint.Candidate{Pass: messagingmaint.PassIdentities, Path: "channel_identities/i", At: old, Linked: true}, rules.KeepLinked, ""},
		"a done inbox row past the cutoff is removed": {
			messagingmaint.Candidate{Pass: messagingmaint.PassInbox, Path: "channel_identities/i/inbox/r", At: old, Status: "done"}, rules.Remove, ""},
		"an inbox row outside channel_identities is foreign": {
			messagingmaint.Candidate{Pass: messagingmaint.PassInbox, Path: "users/uid-test-a/inbox/r", At: old, Status: "done"}, rules.KeepForeign, ""},
		"an expired waitlist entry is removed for the account in its path": {
			messagingmaint.Candidate{Pass: messagingmaint.PassWaitlist, Path: "users/uid-test-b/channel_waitlist/imessage", At: now}, rules.Remove, "uid-test-b"},
		"a waitlist entry outside a user document is foreign": {
			messagingmaint.Candidate{Pass: messagingmaint.PassWaitlist, Path: "channel_waitlist/imessage", At: old}, rules.KeepForeign, ""},
		"a candidate of no known pass is never removed": {
			messagingmaint.Candidate{Pass: "albums", Path: "channel_identities/i", At: old}, rules.KeepForeign, ""},
	}
	for name, tc := range cases {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			got, owner := messagingmaint.Decide(tc.candidate, cut)
			if got != tc.want || owner != tc.owner {
				t.Fatalf("Decide = %s for %q, want %s for %q", got, owner, tc.want, tc.owner)
			}
		})
	}
}

func TestEveryVerdictHasItsOwnDisposition(t *testing.T) {
	t.Parallel()
	seen := make(map[messagingmaint.Disposition]rules.Verdict)
	for _, verdict := range rules.Verdicts() {
		disposition := messagingmaint.FromVerdict(verdict)
		if other, dup := seen[disposition]; dup {
			t.Errorf("verdicts %s and %s share disposition %s", verdict, other, disposition)
		}
		seen[disposition] = verdict
		if !slices.Contains(messagingmaint.Dispositions(), disposition) {
			t.Errorf("disposition %s is not listed", disposition)
		}
	}
	if messagingmaint.FromVerdict(rules.Remove) != messagingmaint.Removed {
		t.Error("only the remove verdict removes")
	}
	if got := messagingmaint.FromVerdict("something new"); got == messagingmaint.Removed {
		t.Error("an unknown verdict must never remove")
	}
	all := slices.Clone(messagingmaint.Dispositions())
	slices.Sort(all)
	if len(slices.Compact(all)) != len(messagingmaint.Dispositions()) {
		t.Error("Dispositions() repeats a value")
	}
}

func TestReceiptRoundTripsAndHoldsOnlyCountsAndTimes(t *testing.T) {
	t.Parallel()
	oldest := instant(t, "2026-10-01T00:00:00Z")
	receipt := messagingmaint.Receipt{
		RetentionDays: 30, Limit: 100, Examine: 1000, Attempts: 2, Now: instant(t, "2026-12-10T21:17:00Z"),
		Passes:    make(map[messagingmaint.Pass]messagingmaint.Tally),
		Positions: make(map[messagingmaint.Pass]messagingmaint.Position),
	}
	receipt.Positions[messagingmaint.PassWaitlist] = messagingmaint.Position{At: oldest, Tied: 3}
	receipt.Passes[messagingmaint.PassProofs] = messagingmaint.Tally{Examined: 3, Removed: 2, Kept: kept(messagingmaint.KeptOwnerDeleting), OldestKept: oldest}
	receipt.Passes[messagingmaint.PassInbox] = messagingmaint.Tally{Exhausted: true}
	checkpoint, err := messagingmaint.Checkpoint(receipt)
	if err != nil {
		t.Fatal(err)
	}
	for _, leak := range []string{"uid-", "channel_identities/", "users/"} {
		if strings.Contains(string(checkpoint), leak) {
			t.Fatalf("checkpoint holds %q: %s", leak, checkpoint)
		}
	}
	back, ok := messagingmaint.Stored(checkpoint)
	if !ok {
		t.Fatalf("Stored(%s) not ok", checkpoint)
	}
	proofs := back.Passes[messagingmaint.PassProofs]
	if back.Attempts != 2 || back.RetentionDays != 30 || proofs.Removed != 2 || proofs.Kept[messagingmaint.KeptOwnerDeleting] != 1 ||
		!proofs.OldestKept.Equal(oldest) || !back.Passes[messagingmaint.PassInbox].Exhausted {
		t.Fatalf("round trip lost a field: %+v", back)
	}
	if at := back.Positions[messagingmaint.PassWaitlist]; !at.At.Equal(oldest) || at.Tied != 3 {
		t.Fatalf("round trip lost the position: %+v", at)
	}
}

func TestStoredOnlyAcceptsAReceiptOfAnAttemptAboveTheFloor(t *testing.T) {
	t.Parallel()
	for _, checkpoint := range []string{``, `null`, `{}`, `{"attempts":0,"retention_days":30}`, `{"attempts":1,"retention_days":6}`, `[1]`} {
		if _, ok := messagingmaint.Stored(json.RawMessage(checkpoint)); ok {
			t.Errorf("Stored(%q) accepted", checkpoint)
		}
	}
	if _, err := messagingmaint.Checkpoint(messagingmaint.Receipt{RetentionDays: 30}); err == nil {
		t.Error("a receipt of no attempt must not be saved")
	}
	if _, err := messagingmaint.Checkpoint(messagingmaint.Receipt{Attempts: 1, RetentionDays: 6}); err == nil {
		t.Error("a receipt below the floor must not be saved")
	}
}

func TestStoredRefusesACorruptPositionAndAcceptsAReceiptWithoutOne(t *testing.T) {
	t.Parallel()
	for positions, want := range map[string]bool{
		``: true, `,"positions":{}`: true, `,"positions":{"proofs":{"tied":1}}`: true,
		`,"positions":{"bogus":{}}`: false, `,"positions":{"proofs":{"tied":-1}}`: false,
	} {
		raw := `{"retention_days":30,"limit":1,"examine":2,"attempts":1,"now":"2026-12-10T21:17:00Z","passes":{}` + positions + `}`
		if _, ok := messagingmaint.Stored(json.RawMessage(raw)); ok != want {
			t.Errorf("Stored(%s) = %v, want %v", raw, ok, want)
		}
	}
}

func TestCorruptPassCountsCannotResetOrExpandBudget(t *testing.T) {
	t.Parallel()
	for _, passes := range []string{
		`{"bogus":{}}`, `{"proofs":{"removed":-1}}`, `{"proofs":{"removed":2,"examined":2}}`,
		`{"proofs":{"examined":1}}`, `{"proofs":{"examined":1,"kept":{"bogus":1}}}`,
		`{"proofs":{"examined":1,"kept":{"removed":1}}}`, `null`,
	} {
		raw := `{"retention_days":30,"limit":1,"examine":2,"attempts":1,"now":"2026-12-10T21:17:00Z","passes":` + passes + `}`
		if _, ok := messagingmaint.Stored(json.RawMessage(raw)); ok {
			t.Errorf("accepted %s", raw)
		}
	}
}
