package searchtools

import (
	"context"
	"fmt"
	"maps"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Definition describes one principal-visible tool.
type Definition struct {
	Name, Description string
	Properties        Object
	Required          []string
}

// Agents resolves and invokes tools for the authenticated principal.
type Agents interface {
	Core(context.Context, apix.Call) ([]Definition, error)
	Apps(context.Context, apix.Call) ([]Definition, error)
	Invoke(context.Context, apix.Call, string, Object) (string, error)
	Calendar(context.Context, apix.Call, Event) (string, error)
}

func (p Ports) registry(ctx context.Context, c apix.Call) ([]Definition, error) {
	core, err := p.Agents.Core(ctx, c)
	if err != nil {
		return nil, err
	}
	apps, err := p.Agents.Apps(ctx, c)
	if err != nil {
		apps = nil
	}
	return slices.Concat(core, apps), nil
}

func (p Ports) tools(ctx context.Context, c apix.Call, _ apix.Input) (apix.Output, error) {
	defs, err := p.registry(ctx, c)
	if err != nil {
		return apix.Output{}, err
	}
	out := []Object{}
	for _, d := range defs {
		if d.Name == "" {
			continue
		}
		props := maps.Clone(d.Properties)
		if props == nil {
			props = Object{}
		}
		delete(props, "config")
		required := slices.DeleteFunc(append([]string{}, d.Required...), func(s string) bool { return s == "config" })
		out = append(out, Object{"name": d.Name, "description": d.Description, "parameters": Object{"type": "object", "properties": props, "required": required}})
	}
	return apix.Output{Body: Object{"tools": out}}, nil
}

func (p Ports) execute(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
	b := struct {
		Name   string `json:"tool_name"`
		Params Object `json:"params"`
	}{Params: Object{}}
	if bad := decode(in, &b, "tool_name"); bad != nil {
		return apix.Output{}, bad
	}
	if b.Params == nil {
		return apix.Output{}, invalid("body", "params")
	}
	defs, err := p.registry(ctx, c)
	if err != nil {
		return apix.Output{}, err
	}
	if b.Name == "" || !slices.ContainsFunc(defs, func(d Definition) bool { return d.Name == b.Name }) {
		return apix.Output{}, reject(404, fmt.Sprintf("Tool '%s' not found", b.Name))
	}
	delete(b.Params, "config")
	text, err := p.Agents.Invoke(ctx, c, b.Name, b.Params)
	response := Object{"result": nil, "error": nil}
	if err != nil {
		response["error"] = "Tool execution failed"
	} else {
		response["result"] = bounded(b.Name, text)
	}
	return apix.Output{Body: response}, nil
}
