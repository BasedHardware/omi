package rules_test

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/rules"
)

func TestOperationMaterial(t *testing.T) {
	t.Parallel()
	base := rules.OperationFacts{
		Tenant: "uid-test-1", Unit: "edge", Method: "POST", Pattern: "/v1/x/{id}",
		IdempotencyKey: "key-1", RequestID: "req-1", Step: "charge",
	}
	change := func(edit func(*rules.OperationFacts)) rules.OperationFacts {
		f := base
		edit(&f)
		return f
	}
	cases := []struct {
		name  string
		other rules.OperationFacts
		same  bool
	}{
		{"a retry with the same idempotency key is the same operation", change(func(f *rules.OperationFacts) { f.RequestID = "req-2" }), true},
		{"surrounding space in the idempotency key does not change the operation", change(func(f *rules.OperationFacts) { f.IdempotencyKey = " key-1 " }), true},
		{"another tenant with the same key is another operation", change(func(f *rules.OperationFacts) { f.Tenant = "uid-test-2" }), false},
		{"another route with the same key is another operation", change(func(f *rules.OperationFacts) { f.Pattern = "/v1/y/{id}" }), false},
		{"another method with the same key is another operation", change(func(f *rules.OperationFacts) { f.Method = "PUT" }), false},
		{"another unit with the same key is another operation", change(func(f *rules.OperationFacts) { f.Unit = "other" }), false},
		{"another step of the same request is another operation", change(func(f *rules.OperationFacts) { f.Step = "refund" }), false},
		{"another key is another operation", change(func(f *rules.OperationFacts) { f.IdempotencyKey = "key-2" }), false},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			got := rules.OperationMaterial(base) == rules.OperationMaterial(tc.other)
			if got != tc.same {
				t.Fatalf("same material = %v, want %v", got, tc.same)
			}
		})
	}
}

func TestOperationMaterialWithoutAKeyIsPerRequest(t *testing.T) {
	t.Parallel()
	first := rules.OperationFacts{Tenant: "uid-test-1", Unit: "edge", Method: "POST", Pattern: "/v1/x", RequestID: "req-1", Step: "charge"}
	second := first
	second.RequestID = "req-2"
	if rules.OperationMaterial(first) == rules.OperationMaterial(second) {
		t.Fatal("two requests with no idempotency key share an operation")
	}
	blank := first
	blank.IdempotencyKey = "   "
	if rules.OperationMaterial(first) != rules.OperationMaterial(blank) {
		t.Fatal("a blank idempotency key is not treated as absent")
	}
}

func TestOperationMaterialFieldsCannotBleedIntoEachOther(t *testing.T) {
	t.Parallel()
	a := rules.OperationFacts{Tenant: "ab", Unit: "c", RequestID: "r", Step: "s"}
	b := rules.OperationFacts{Tenant: "a", Unit: "bc", RequestID: "r", Step: "s"}
	if rules.OperationMaterial(a) == rules.OperationMaterial(b) {
		t.Fatal("moving a byte between two fields kept the material")
	}
}
