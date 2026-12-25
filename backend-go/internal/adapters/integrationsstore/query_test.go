package integrationsstore

import "testing"

func TestLegacyNumericValues(t *testing.T) {
	t.Parallel()
	if !truth(int64(1)) || truth(int64(0)) {
		t.Fatal("integer connection flags must follow Python truthiness")
	}
	if value, valid := storedBool(int64(1)); !valid || !value {
		t.Fatal("the stored integer 1 must decode to true")
	}
	stamp, err := parseEpoch(20_000_000_000)
	if err != nil || stamp.Unix() != 20_000_000_000 {
		t.Fatalf("the boundary timestamp must use seconds, got %v (%v)", stamp, err)
	}
}
