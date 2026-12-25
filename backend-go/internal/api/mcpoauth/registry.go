package mcpoauth

import (
	_ "embed"
	"encoding/json"
	"fmt"
	"slices"
	"time"
)

// registryGen is generated from backend/utils/mcp_server/registry.py and backend/utils/mcp_context.py by
// backend-go/scripts/gen_mcp_registry.py. Edit the Python sources and regenerate; never edit the JSON.
//
//go:embed registry_gen.json
var registryGen []byte

// Lifecycle is a tool's place in its deprecation path.
type Lifecycle string

// Lifecycles.
const (
	LifecycleActive     Lifecycle = "active"
	LifecycleDeprecated Lifecycle = "deprecated"
	LifecycleRetired    Lifecycle = "retired"
)

// ToolSpec is one hosted MCP tool: the generated ToolSpec.list_entry() document and its policy.
type ToolSpec struct {
	Name  string `json:"name"`
	Scope string `json:"scope"`
	// Gate names the runtime flag Python requires before tools/list shows the tool. Go hides a gated
	// tool until it reads that flag.
	Gate          string          `json:"gate,omitempty"`
	Lifecycle     Lifecycle       `json:"lifecycle"`
	Replacement   string          `json:"replacement,omitempty"`
	SunsetDate    string          `json:"sunset_date,omitempty"`
	MigrationHint string          `json:"migration_hint,omitempty"`
	Entry         json.RawMessage `json:"entry"`
}

type registry struct {
	Instructions string     `json:"instructions"`
	Tools        []ToolSpec `json:"tools"`
}

// loadRegistry decodes and checks the generated registry.
func loadRegistry(raw []byte) (registry, error) {
	var r registry
	if err := json.Unmarshal(raw, &r); err != nil {
		return registry{}, fmt.Errorf("tool registry: %w", err)
	}
	if r.Instructions == "" || len(r.Tools) == 0 {
		return registry{}, fmt.Errorf("tool registry: no instructions or tools")
	}
	seen := map[string]bool{}
	for _, t := range r.Tools {
		var entry struct {
			Name string `json:"name"`
		}
		if json.Unmarshal(t.Entry, &entry) != nil || entry.Name != t.Name || t.Scope == "" || seen[t.Name] {
			return registry{}, fmt.Errorf("tool registry: bad or repeated entry %q", t.Name)
		}
		seen[t.Name] = true
		if err := t.checkLifecycle(); err != nil {
			return registry{}, err
		}
	}
	return r, nil
}

func (t ToolSpec) checkLifecycle() error {
	switch t.Lifecycle {
	case LifecycleActive:
		if t.Replacement == "" && t.SunsetDate == "" && t.MigrationHint == "" {
			return nil
		}
	case LifecycleDeprecated, LifecycleRetired:
		if t.Replacement != "" && validDate(t.SunsetDate) && len([]rune(t.MigrationHint)) <= 240 {
			return nil
		}
	}
	return fmt.Errorf("tool registry: %s has an invalid lifecycle", t.Name)
}

func validDate(s string) bool {
	_, err := time.Parse(time.DateOnly, s)
	return err == nil
}

// scope is the scope a tool requires, or "" for an unknown tool.
func (r registry) scope(name string) string {
	for _, t := range r.Tools {
		if t.Name == name {
			return t.Scope
		}
	}
	return ""
}

// list is the tools/list payload for a credential holding scopes, in registry order.
// hidden reports whether a retired tool stays out of the list. A connection whose scopes do not
// cover the replacement keeps seeing the old tool.
func (r registry) hidden(t ToolSpec, scopes []string) bool {
	return t.Lifecycle == LifecycleRetired && !slices.ContainsFunc(r.Tools, func(other ToolSpec) bool {
		return other.Name == t.Replacement && !slices.Contains(scopes, other.Scope)
	})
}

func (r registry) list(scopes []string) []json.RawMessage {
	entries := []json.RawMessage{}
	for _, t := range r.Tools {
		if t.Gate == "" && !r.hidden(t, scopes) && slices.Contains(scopes, t.Scope) {
			entries = append(entries, t.Entry)
		}
	}
	return entries
}
