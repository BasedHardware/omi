package gatewaypolicy

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/gatewaypolicy/rules"
)

// TestHoldout runs the held-out vectors: 600 cases on 60 randomly built routes, random
// messages and random usage, drawn with a fixed seed by holdout.py. They were committed
// before any Go rule was written and were not looked at while the rules were, so they
// test the rules on inputs nobody chose with the Go code in mind.
func TestHoldout(t *testing.T) {
	runVectors(t, "holdout", 600, func(w world, in fields) fields {
		switch in.str("kind") {
		case "fallback":
			resolved := w.resolved(in.str("route"), in.str("last_known_good"))
			class := failureClass(t, in.str("failure_class"))
			selected, _ := rules.SelectLKG(resolved, class)
			return fields{
				"lkg_eligible":  rules.LKGEligible(resolved.Lane, resolved.Active, class),
				"next_provider": nextProvider(w, resolved.Active, class),
				"lkg_route":     selected.ID,
			}
		case "serving":
			return serve(w, in)
		case "cost":
			return estimate(t, w, in)
		}
		t.Fatalf("unknown holdout vector kind %q", in.str("kind"))
		return nil
	})
}
