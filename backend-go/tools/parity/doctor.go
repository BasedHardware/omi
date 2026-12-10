package main

import (
	"context"
	"fmt"
	"io"
	"sort"
	"strings"
)

// doctor prints what only the harness can know about this checkout: the harness digest,
// the registered units, and whether the working tree's changes stay inside one unit's
// write scope. It changes nothing. scripts/cloud-doctor.sh prints the tool and service half.
func doctor(ctx context.Context, t tree, out io.Writer) error {
	digest, err := harnessDigest(t)
	if err != nil {
		return err
	}
	fmt.Fprintf(out, "harness   %s\n", short(digest))
	reg, err := t.registry()
	if err != nil {
		return err
	}
	fmt.Fprintf(out, "units     %d registered: %s\n", len(reg.Units), strings.Join(reg.ids(), " "))
	base, ref, err := t.integrationBase(ctx)
	if err != nil {
		fmt.Fprintf(out, "scope     unknown: %v\n", err)
		return nil
	}
	changed, err := t.workingChanges(ctx, base)
	if err != nil {
		fmt.Fprintf(out, "scope     unknown: %v\n", err)
		return nil
	}
	fmt.Fprintf(out, "scope     %s\n", scopeLine(reg, changed, ref, base))
	return nil
}

// scopeLine names the one unit whose write scope holds every changed path, or says how many
// paths fall outside the best candidate.
func scopeLine(reg registry, changed []string, ref, base string) string {
	against := fmt.Sprintf("against %s at %s", ref, short(base))
	if len(changed) == 0 {
		return "clean: no change " + against
	}
	best, bestOutside := "", changed
	for _, id := range reg.ids() {
		var outside []string
		globs := reg.Units[id].scope()
		for _, path := range changed {
			if !matchAny(globs, path) {
				outside = append(outside, path)
			}
		}
		if len(outside) < len(bestOutside) {
			best, bestOutside = id, outside
		}
	}
	if len(bestOutside) == 0 {
		return fmt.Sprintf("ok: %d changed path(s) all inside unit %s, %s", len(changed), best, against)
	}
	sort.Strings(bestOutside)
	shown := bestOutside
	if len(shown) > 5 {
		shown = shown[:5]
	}
	closest := "no unit"
	if best != "" {
		closest = "unit " + best
	}
	return fmt.Sprintf("OUTSIDE: %d of %d changed path(s) are outside %s, %s (first: %s). "+
		"Expected only on the harness or captain lane; a port lane must stay inside its unit",
		len(bestOutside), len(changed), closest, against, strings.Join(shown, ", "))
}
