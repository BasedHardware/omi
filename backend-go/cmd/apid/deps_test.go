package main

import (
	"os/exec"
	"strings"
	"testing"
)

// The production build (no tags) must not link the fixture key loader or the
// testing package: only the apidfixture build may verify against a local JWKS.
func TestProductionBuildHasNoFixture(t *testing.T) {
	t.Parallel()
	out, err := exec.CommandContext(t.Context(), "go", "list", "-deps", ".").Output()
	if err != nil {
		t.Fatal(err)
	}
	for pkg := range strings.FieldsSeq(string(out)) {
		if pkg == "testing" || strings.HasSuffix(pkg, "/jwksfixture") {
			t.Errorf("production apid links %s", pkg)
		}
	}
	tagged, err := exec.CommandContext(t.Context(), "go", "list", "-tags", "apidfixture", "-deps", ".").Output()
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(string(tagged), "/jwksfixture\n") {
		t.Error("apidfixture build lost the fixture loader")
	}
}
