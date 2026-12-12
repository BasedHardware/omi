package apix_test

import (
	"context"
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// A Call is what an adapter passes to docstore.Fenced.
var _ docstore.Live = apix.Call(nil)

func TestTypedRunsDecodeThenHandlerThenEncode(t *testing.T) {
	t.Parallel()
	handler := apix.Typed(
		func(in apix.Input) (string, *apix.Error) {
			if len(in.Body) == 0 {
				return "", apix.Invalid(apix.Issue{Type: "missing", Loc: []any{"body"}, Msg: "Field required"})
			}
			return string(in.Body), nil
		},
		func(_ context.Context, call apix.Call, req string) (string, error) {
			if req == "fail" {
				return "", errors.New("adapter fault")
			}
			return call.Tenant() + ":" + req, nil
		},
		func(resp string) apix.Output { return apix.Output{Status: 201, Body: resp} },
	)
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: "uid-test-1"}})

	out, err := handler(t.Context(), call, apix.Input{Body: []byte("hello")})
	if err != nil || out.Status != 201 || out.Body != "uid-test-1:hello" {
		t.Fatalf("out = %+v, err = %v", out, err)
	}
	_, err = handler(t.Context(), call, apix.Input{})
	if refused, ok := errors.AsType[*apix.Error](err); !ok || refused.Status != 422 || refused.Reason != apix.ReasonInvalidRequest {
		t.Fatalf("a refused decode returned %v", err)
	}
	if _, err = handler(t.Context(), call, apix.Input{Body: []byte("fail")}); err == nil {
		t.Fatal("the handler's error was dropped")
	}
}

func TestCallOperationIsStableForAnIdempotencyKeyAndUniqueWithout(t *testing.T) {
	t.Parallel()
	principal := apix.Principal{Class: apix.AuthFirebaseUser, Tenant: "uid-test-1"}
	keyed := apixtest.Spec{Principal: principal, IdempotencyKey: "key-1", Unit: "edge", Method: "POST", Pattern: "/v1/x"}
	first, second := apixtest.NewCall(t.Context(), t, keyed), apixtest.NewCall(t.Context(), t, keyed)
	if first.Operation("charge") != second.Operation("charge") {
		t.Fatal("the same idempotency key gave two operations")
	}
	if first.Operation("charge") == first.Operation("refund") {
		t.Fatal("two steps share an operation")
	}
	if got := len(first.Operation("charge")); got != 32 {
		t.Fatalf("operation id has %d characters", got)
	}
	other := keyed
	other.Principal.Tenant = "uid-test-2"
	if apixtest.NewCall(t.Context(), t, other).Operation("charge") == first.Operation("charge") {
		t.Fatal("two tenants share an operation")
	}
}

func TestClosedSetsListEveryValueOnce(t *testing.T) {
	t.Parallel()
	check := func(name string, values []string) {
		seen := map[string]bool{}
		for _, v := range values {
			if v == "" || seen[v] {
				t.Errorf("%s: %q is empty or listed twice", name, v)
			}
			seen[v] = true
		}
	}
	strs := func(n int, at func(int) string) []string {
		out := make([]string, n)
		for i := range out {
			out[i] = at(i)
		}
		return out
	}
	check("AuthClasses", strs(len(apix.AuthClasses()), func(i int) string { return apix.AuthClasses()[i].String() }))
	check("ShellReasons", strs(len(apix.ShellReasons()), func(i int) string { return string(apix.ShellReasons()[i]) }))
	check("Surfaces", strs(len(apix.Surfaces()), func(i int) string { return string(apix.Surfaces()[i]) }))
	check("DataDomains", strs(len(apix.DataDomains()), func(i int) string { return string(apix.DataDomains()[i]) }))
	check("TimeoutClasses", strs(len(apix.TimeoutClasses()), func(i int) string { return string(apix.TimeoutClasses()[i]) }))
	check("RateSubjects", strs(len(apix.RateSubjects()), func(i int) string { return string(apix.RateSubjects()[i]) }))
	for _, class := range apix.AuthClasses() {
		if class.Kind() == "" {
			t.Errorf("auth class %s has no principal kind", class.String())
		}
	}
	for _, class := range apix.TimeoutClasses() {
		if apix.DefaultTimeouts()[class] <= 0 {
			t.Errorf("timeout class %s has no default duration", class)
		}
	}
}
