package rules_test

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls/rules"
)

func TestARecordTakesItsOwnersLevelAndOnlyEnhancedSeals(t *testing.T) {
	t.Parallel()
	for name, c := range map[string]struct {
		exists bool
		stored any
		want   string
		seals  bool
	}{
		"no profile is enhanced":                         {false, nil, "enhanced", true},
		"a profile without a level is enhanced":          {true, nil, "enhanced", true},
		"an empty level is enhanced":                     {true, "", "enhanced", true},
		"a level that is not text is enhanced":           {true, int64(5), "enhanced", true},
		"enhanced is enhanced":                           {true, "enhanced", "enhanced", true},
		"standard stores the number plain":               {true, "standard", "standard", false},
		"another level keeps its label and stores plain": {true, "e2ee", "e2ee", false},
	} {
		level := rules.OwnerLevel(c.exists, c.stored)
		if level != c.want || rules.Seals(level) != c.seals {
			t.Errorf("%s: level %q seals %v", name, level, rules.Seals(level))
		}
	}
}

func TestAnEnhancedRecordStoresNoFriendlyName(t *testing.T) {
	t.Parallel()
	name := "+15550100001"
	if rules.FriendlyName(rules.LevelEnhanced, &name) != nil {
		t.Fatal("an enhanced record stores no friendly name")
	}
	if got := rules.FriendlyName(rules.LevelStandard, &name); got == nil || *got != name {
		t.Fatal("a standard record stores the provider's friendly name")
	}
	if rules.FriendlyName(rules.LevelStandard, nil) != nil {
		t.Fatal("no provider name stays none")
	}
}

func TestFindPrefersAHashMatchThenThePlainNumber(t *testing.T) {
	t.Parallel()
	rows := []rules.Row{{ID: "plain", Number: "+15550100001"}, {ID: "sealed", Number: "c2VhbGVk", Hash: "h1"},
		{ID: "other", Number: "+15550100009", Hash: "h9"}}
	for name, c := range map[string]struct {
		number, hash, want string
		found              bool
	}{
		"a hash match wins over an earlier plain match":    {"+15550100001", "h1", "sealed", true},
		"a plain match when no hash matches":               {"+15550100001", "h0", "plain", true},
		"no match":                                         {"+15550100002", "h2", "", false},
		"an empty stored hash never matches an empty hash": {"+15550100003", "", "", false},
	} {
		if id, found := rules.Find(rows, c.number, c.hash); id != c.want || found != c.found {
			t.Errorf("%s: Find = %q, %v", name, id, found)
		}
	}
}

func TestThePrimaryIsTheFirstMarkedElseTheFirst(t *testing.T) {
	t.Parallel()
	if rules.PrimaryIndex(nil) != -1 {
		t.Fatal("no numbers, no primary")
	}
	if rules.PrimaryIndex([]rules.Row{{ID: "a"}, {ID: "b", Primary: true}, {ID: "c", Primary: true}}) != 1 {
		t.Fatal("the first marked primary")
	}
	if rules.PrimaryIndex([]rules.Row{{ID: "a"}, {ID: "b"}}) != 0 {
		t.Fatal("with none marked, the first")
	}
	if !rules.FirstIsPrimary(0) || rules.FirstIsPrimary(1) {
		t.Fatal("only the owner's first number is created primary")
	}
}
