package rules_test

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls/rules"
)

func now() time.Time { return time.Date(2026, 12, 10, 21, 38, 49, 0, time.UTC) }

func claimAged(age time.Duration, c rules.Claim) rules.Claim {
	c.Exists, c.Created, c.Dated = true, now().Add(-age), true
	return c
}

func TestBeginPlacesOneCallPerOperationAndHoldsANumberForItsClaimant(t *testing.T) {
	t.Parallel()
	const me, other, op = "uid-test-1", "uid-test-2", "op-1"
	for name, c := range map[string]struct {
		claim rules.Claim
		want  rules.Decision
	}{
		"no claim starts": {rules.Claim{}, rules.Start},
		"an expired claim of another user is replaced":                  {claimAged(301*time.Second, rules.Claim{UID: other}), rules.Start},
		"an undated claim is replaced":                                  {rules.Claim{Exists: true, UID: other}, rules.Start},
		"another user's accepted claim holds":                           {claimAged(time.Minute, rules.Claim{UID: other}), rules.Held},
		"another user's intent holds":                                   {claimAged(time.Minute, rules.Claim{Claimant: other, Operation: "x"}), rules.Held},
		"a claim exactly at the TTL still holds":                        {claimAged(300*time.Second, rules.Claim{UID: other}), rules.Held},
		"my own claim from another request is replaced":                 {claimAged(time.Minute, rules.Claim{UID: me, Operation: "op-0", HasResult: true}), rules.Start},
		"my own claim written by Python is replaced":                    {claimAged(time.Minute, rules.Claim{UID: me}), rules.Start},
		"the same operation with a recorded result is replayed":         {claimAged(time.Minute, rules.Claim{UID: me, Claimant: me, Operation: op, HasResult: true}), rules.Replay},
		"the same operation with no result is held, not paid again":     {claimAged(time.Minute, rules.Claim{Claimant: me, Operation: op}), rules.Held},
		"the same operation accepted without a readable result is held": {claimAged(time.Minute, rules.Claim{UID: me, Operation: op}), rules.Held},
		"the same operation after the TTL starts again":                 {claimAged(301*time.Second, rules.Claim{Claimant: me, Operation: op}), rules.Start},
	} {
		if got := rules.Begin(c.claim, me, op, now()); got != c.want {
			t.Errorf("%s: Begin = %v, want %v", name, got, c.want)
		}
	}
}

func TestStandLetsOnlyTheUserWhoseCallWasAcceptedCompleteWithinTheTTL(t *testing.T) {
	t.Parallel()
	const me, other = "uid-test-1", "uid-test-2"
	for name, c := range map[string]struct {
		claim rules.Claim
		want  rules.Standing
	}{
		"no row is not mine":                               {rules.Claim{}, rules.NotMine},
		"my accepted claim is mine":                        {claimAged(time.Minute, rules.Claim{UID: me}), rules.Mine},
		"another user's claim is not mine":                 {claimAged(time.Minute, rules.Claim{UID: other}), rules.NotMine},
		"my intent whose call is not recorded is not mine": {claimAged(time.Minute, rules.Claim{Claimant: me, Operation: "op"}), rules.NotMine},
		"a row with no uid is not mine":                    {claimAged(time.Minute, rules.Claim{}), rules.NotMine},
		"my claim exactly at the TTL is mine":              {claimAged(300*time.Second, rules.Claim{UID: me}), rules.Mine},
		"my claim past the TTL is expired":                 {claimAged(301*time.Second, rules.Claim{UID: me}), rules.Expired},
		"another user's claim past the TTL is expired":     {claimAged(time.Hour, rules.Claim{UID: other}), rules.Expired},
		"an undated row is expired":                        {rules.Claim{Exists: true, UID: me}, rules.Expired},
	} {
		if got := rules.Stand(c.claim, me, now()); got != c.want {
			t.Errorf("%s: Stand = %v, want %v", name, got, c.want)
		}
	}
}

func TestOnlyTheOperationThatWroteAClaimOwnsIt(t *testing.T) {
	t.Parallel()
	mine := rules.Claim{Exists: true, Claimant: "uid-test-1", Operation: "op-1"}
	if !rules.Owns(mine, "uid-test-1", "op-1") || rules.Owns(mine, "uid-test-1", "op-2") ||
		rules.Owns(mine, "uid-test-2", "op-1") || rules.Owns(rules.Claim{}, "", "") {
		t.Fatal("a claim is owned by its writer's uid and operation, and only while it exists")
	}
}

func TestISOTimeIsPythonsIsoformatAndParseReadsItBack(t *testing.T) {
	t.Parallel()
	// Both expected strings are datetime(...).isoformat() of the same instants.
	micros := time.Date(2026, 12, 10, 21, 38, 49, 123456789, time.UTC)
	if got := rules.ISOTime(micros); got != "2026-12-10T21:38:49.123456+00:00" {
		t.Fatalf("with microseconds: %s", got)
	}
	if got := rules.ISOTime(now().In(time.FixedZone("x", 3600))); got != "2026-12-10T21:38:49+00:00" {
		t.Fatalf("whole second, any zone: %s", got)
	}
	for name, c := range map[string]struct {
		in   string
		want time.Time
		ok   bool
	}{
		"what isoformat writes":           {"2026-12-10T21:38:49.123456+00:00", micros.Truncate(time.Microsecond), true},
		"no fraction":                     {"2026-12-10T21:38:49+00:00", now(), true},
		"no offset is UTC":                {"2026-12-10T21:38:49", now(), true},
		"a space separator and an offset": {"2026-12-10 23:38:49+02:00", now(), true},
		"a Z":                             {"2026-12-10T21:38:49Z", now(), true},
		"a short fraction":                {"2026-12-10T21:38:49.5+00:00", now().Add(500 * time.Millisecond), true},
		"text that is not a time":         {"garbage", time.Time{}, false},
		"the text None":                   {"None", time.Time{}, false},
		"empty":                           {"", time.Time{}, false},
	} {
		got, ok := rules.ParseISOTime(c.in)
		if ok != c.ok || !got.Equal(c.want) {
			t.Errorf("%s: ParseISOTime(%q) = %v, %v", name, c.in, got, ok)
		}
	}
}
