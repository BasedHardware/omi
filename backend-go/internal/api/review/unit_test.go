package review_test

import (
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
)

func TestReviewAdmissionAndProjectType(t *testing.T) {
	t.Parallel()
	for _, test := range []struct {
		name    string
		enabled bool
		query   []string
		status  int
	}{
		{name: "dark", status: 404},
		{name: "missing type", enabled: true, status: 422},
		{name: "wrong type", enabled: true, query: []string{"person"}, status: 422},
	} {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()
			call := apixtest.NewCall(t.Context(), t, apixtest.Spec{})
			unit := review.Unit(nil, test.enabled, func() bool { return true })
			for _, route := range unit.Routes {
				if route.Pattern != "/v1/entities" {
					continue
				}
				_, err := route.Handle(t.Context(), call, apix.Input{Query: func(string) []string { return test.query }})
				var refusal *apix.Error
				if !errors.As(err, &refusal) || refusal.Status != test.status {
					t.Fatalf("status = %v, want %d", err, test.status)
				}
				return
			}
			t.Fatal("project route unavailable")
		})
	}
}

func TestZoneRequiresNormalizedKey(t *testing.T) {
	t.Parallel()
	for _, key := range []string{"America//Chicago", "America/./Chicago"} {
		if got := review.ParseZone(key); got != nil {
			t.Errorf("zone %q = %v, want profile fallback", key, got)
		}
	}
}
