package main

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

const registrySeriesBudget = 10_000

func TestRegisteredDeclarations(t *testing.T) {
	checkRegistry(t, registeredUnits())
}

func checkRegistry(t *testing.T, reg registry) {
	t.Helper()
	var declarations []apitest.Declaration
	var names []string
	for _, d := range reg {
		names = append(names, d.Declaration.Name)
		declarations = append(declarations, apitest.Declaration{Unit: d.Declaration, ReadOnly: d.Mode == ModeReadOnly})
	}
	if len(names) > 0 {
		if _, err := reg.resolve(ModeFull, names); err != nil {
			t.Error(err)
		}
	}
	apitest.CheckDeclarations(t, declarations, registrySeriesBudget)
}
