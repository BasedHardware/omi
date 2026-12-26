package userstail

import (
	"context"
	"encoding/json"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type migration struct {
	Kind   *string `json:"type"`
	ID     *string `json:"id"`
	Target *string `json:"target_level"`
}

func target(v *string) error {
	if v == nil {
		return invalid("body", "target_level")
	}
	if *v != "enhanced" {
		return Refuse(400, "Invalid target_level. Only migration to 'enhanced' is supported.")
	}
	return nil
}

func known(kind string) bool {
	return slices.Contains([]string{"conversation", "chat", "memory"}, kind)
}

func (p Ports) inventory(ctx context.Context, c call, in input) (output, error) {
	level, set := query(in, "target_level")
	if !set {
		return output{}, invalid("query", "target_level")
	}
	if err := target(&level); err != nil {
		return output{}, err
	}
	list, err := p.Privacy.Inventory(ctx, c)
	return output{Body: object{"needs_migration": list}}, err
}

func (p Ports) migrate(ctx context.Context, c call, in input) (output, error) {
	var v migration
	if json.Unmarshal(in.Body, &v) != nil || v.Target == nil {
		return output{}, invalid("body", "target_level")
	}
	if err := target(v.Target); err != nil {
		return output{}, err
	}
	if v.Kind == nil || v.ID == nil {
		return output{Body: object{"status": "ok", "message": "Migration status set."}}, p.Privacy.Level(ctx, c, false)
	}
	if !known(*v.Kind) {
		return output{}, Refuse(400, "Unknown object type for migration: "+*v.Kind)
	}
	if err := p.Privacy.Migrate(ctx, c, *v.Kind, *v.Target, []string{*v.ID}); err != nil {
		name := *v.Kind
		if name == "chat" {
			name = "chat message"
		}
		return output{}, Refuse(500, "Failed to migrate "+name+" "+*v.ID)
	}
	return ok(nil)
}

func (p Ports) finalize(ctx context.Context, c call, in input) (output, error) {
	var v migration
	if json.Unmarshal(in.Body, &v) != nil {
		return output{}, invalid("body", "target_level")
	}
	if err := target(v.Target); err != nil {
		return output{}, err
	}
	return ok(p.Privacy.Level(ctx, c, true))
}

func (p Ports) batch(ctx context.Context, c call, in input) (output, error) {
	var body struct {
		Requests []migration `json:"requests"`
	}
	if json.Unmarshal(in.Body, &body) != nil || body.Requests == nil {
		var raw map[string]json.RawMessage
		if json.Valid(in.Body) && json.Unmarshal(in.Body, &raw) != nil {
			return output{}, apix.Invalid(apix.Issue{Type: "model_attributes_type", Loc: []any{"body"}, Input: json.RawMessage(in.Body), Msg: "Input should be a valid dictionary or object to extract fields from"})
		}
		if data := raw["requests"]; len(data) > 0 && data[0] != '[' {
			return output{}, apix.Invalid(apix.Issue{Type: "list_type", Loc: []any{"body", "requests"}, Input: data, Msg: "Input should be a valid list"})
		}
		return output{}, invalid("body", "requests")
	}
	type group struct{ kind, level string }
	grouped := map[group][]string{}
	var order []group
	for _, r := range body.Requests {
		if r.Kind == nil || r.Target == nil || r.ID == nil {
			return output{}, invalid("body", "requests")
		}
		if err := target(r.Target); err != nil {
			return output{}, err
		}
		g := group{*r.Kind, *r.Target}
		if grouped[g] == nil {
			order = append(order, g)
		}
		grouped[g] = append(grouped[g], *r.ID)
	}
	var failures []string
	for _, g := range order {
		if !known(g.kind) {
			failures = append(failures, "Unknown object type for migration: "+g.kind)
		} else if err := p.Privacy.Migrate(ctx, c, g.kind, g.level, grouped[g]); err != nil {
			failures = append(failures, "Failed to migrate batch of type "+g.kind)
		}
	}
	if len(failures) > 0 {
		return output{}, Refuse(500, object{"message": "Some objects failed to migrate.", "errors": failures})
	}
	return ok(nil)
}
