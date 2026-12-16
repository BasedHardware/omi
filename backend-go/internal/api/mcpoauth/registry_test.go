package mcpoauth

import (
	"encoding/json"
	"slices"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth/rules"
)

// registry_gen.json matching the Python sources is checked by backend/tests/unit/test_mcp_go_registry_gen.py.
func TestRegistry(t *testing.T) {
	reg, err := loadRegistry(registryGen)
	if err != nil {
		t.Fatal(err)
	}
	if len(reg.Tools) != 29 || reg.Instructions == "" {
		t.Fatalf("%d tools", len(reg.Tools))
	}
	for _, tool := range reg.Tools {
		var entry struct {
			Security []struct {
				Scopes []string `json:"scopes"`
			} `json:"securitySchemes"`
		}
		if err := json.Unmarshal(tool.Entry, &entry); err != nil || len(entry.Security) != 1 || !slices.Equal(entry.Security[0].Scopes, []string{tool.Scope}) {
			t.Fatalf("%s advertises %+v, requires %s", tool.Name, entry.Security, tool.Scope)
		}
		if !slices.Contains(rules.SupportedScopes(), tool.Scope) {
			t.Fatalf("%s requires unsupported scope %s", tool.Name, tool.Scope)
		}
		// David, 2026-12-14: a read-only key or connector reaches every read tool.
		if strings.HasSuffix(tool.Scope, ".read") && !slices.Contains(rules.ReadOnlyScopes(), tool.Scope) {
			t.Fatalf("read tool %s is outside the read-only default scopes", tool.Name)
		}
	}
	if got := len(reg.list(rules.ReadOnlyScopes())); got == 0 || got >= len(reg.list(rules.SupportedScopes())) {
		t.Fatalf("read-only tools/list has %d tools", got)
	}
}

type schema struct {
	Type                 any               `json:"type"`
	Required             []string          `json:"required"`
	Properties           map[string]schema `json:"properties"`
	AdditionalProperties any               `json:"additionalProperties"`
	AnyOf                []schema          `json:"anyOf"`
	OneOf                []schema          `json:"oneOf"`
	AllOf                []schema          `json:"allOf"`
}

// Strict clients validate structuredContent against outputSchema, so the keys lifecycle adds must be declared.
func TestOutputSchemaGuidance(t *testing.T) {
	reg, err := loadRegistry(registryGen)
	if err != nil {
		t.Fatal(err)
	}
	for _, tool := range reg.Tools {
		var entry struct {
			Output schema `json:"outputSchema"`
		}
		if err := json.Unmarshal(tool.Entry, &entry); err != nil || len(entry.Output.AnyOf) < 2 {
			t.Fatalf("%s outputSchema: %v", tool.Name, err)
		}
		for _, branch := range entry.Output.AnyOf {
			if slices.Equal(branch.Required, []string{"error"}) {
				fields := branch.Properties["error"].Properties
				if _, ok := fields["replacement"]; !ok {
					t.Fatalf("%s error branch lacks replacement", tool.Name)
				}
				if _, ok := fields["migration_hint"]; !ok {
					t.Fatalf("%s error branch lacks migration_hint", tool.Name)
				}
				continue
			}
			guidance := branch.Properties["_guidance"].Properties
			for _, k := range []string{"code", "hint", "replacement"} {
				if _, ok := guidance[k]; !ok {
					t.Fatalf("%s success branch lacks _guidance.%s", tool.Name, k)
				}
			}
		}
		strict(t, tool.Name, entry.Output)
	}
}

// strict fails on any object branch that refuses unknown keys without declaring _guidance.
func strict(t *testing.T, name string, s schema) {
	t.Helper()
	if s.AdditionalProperties == false {
		if _, ok := s.Properties["_guidance"]; !ok {
			t.Fatalf("%s: a branch with additionalProperties false must declare _guidance", name)
		}
	}
	for _, branches := range [][]schema{s.AnyOf, s.OneOf, s.AllOf} {
		for _, b := range branches {
			strict(t, name, b)
		}
	}
}

func TestLifecycle(t *testing.T) {
	ok := []ToolSpec{
		{Name: "a", Lifecycle: LifecycleActive},
		{Name: "d", Lifecycle: LifecycleDeprecated, Replacement: "x", SunsetDate: "2027-03-15", MigrationHint: "use x"},
		{Name: "r", Lifecycle: LifecycleRetired, Replacement: "x", SunsetDate: "2027-03-15"},
	}
	bad := []ToolSpec{
		{Name: "missing"},
		{Name: "active with sunset", Lifecycle: LifecycleActive, SunsetDate: "2027-03-15"},
		{Name: "no replacement", Lifecycle: LifecycleDeprecated, SunsetDate: "2027-03-15"},
		{Name: "bad date", Lifecycle: LifecycleRetired, Replacement: "x", SunsetDate: "15/03/2027"},
		{Name: "long hint", Lifecycle: LifecycleDeprecated, Replacement: "x", SunsetDate: "2027-03-15", MigrationHint: strings.Repeat("h", 241)},
	}
	for _, s := range ok {
		if err := s.checkLifecycle(); err != nil {
			t.Fatal(err)
		}
	}
	for _, s := range bad {
		if s.checkLifecycle() == nil {
			t.Fatalf("%s accepted", s.Name)
		}
	}
	entry := func(name string) json.RawMessage { return json.RawMessage(`{"name":"` + name + `"}`) }
	reg := registry{Tools: []ToolSpec{
		{Name: "a", Scope: "s", Lifecycle: LifecycleActive, Entry: entry("a")},
		{Name: "d", Scope: "s", Lifecycle: LifecycleDeprecated, Entry: entry("d")},
		{Name: "r", Scope: "s", Lifecycle: LifecycleRetired, Entry: entry("r")},
		{Name: "g", Scope: "s", Lifecycle: LifecycleActive, Gate: "FLAG", Entry: entry("g")},
		{Name: "o", Scope: "other", Lifecycle: LifecycleActive, Entry: entry("o")},
	}}
	var names []string
	for _, e := range reg.list([]string{"s"}) {
		names = append(names, string(e))
	}
	if strings.Join(names, ",") != `{"name":"a"},{"name":"d"}` || reg.scope("r") != "s" || reg.scope("zz") != "" {
		t.Fatalf("tools/list %v", names)
	}
}
