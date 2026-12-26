package rules

import (
	"sort"
	"strconv"
)

// CanonicalRequest is the byte string a keyed operation's fingerprint is computed over. It
// is the Go twin of canonical_request in backend/llm_gateway/idempotency_request.py and must
// produce the same bytes: both runtimes must agree that a retry is the same request.
//
// The value is [body, credential source, forwarded keys] with sorted keys, plus the order of
// every "properties" object in a structured-output schema. Sorting would otherwise hide a
// reordered schema, and providers treat property order as part of the request.
func CanonicalRequest(body Value, source string, forwarded map[string]string) ([]byte, error) {
	keys := Value{Kind: KindObject}
	for provider, key := range forwarded {
		keys.Obj = append(keys.Obj, Member{Key: provider, Val: String(key)})
	}
	canonical := Value{Kind: KindArray, Arr: []Value{body, String(source), keys}}
	if orders := structuredPropertyOrders(body); len(orders) > 0 {
		canonical.Arr = append(canonical.Arr, Value{Kind: KindArray, Arr: orders})
	}
	return Encode(canonical, Format{SortKeys: true, ASCII: true})
}

func structuredPropertyOrders(body Value) []Value {
	var out []Value
	if format, ok := body.Get("response_format"); ok {
		kind, _ := format.Get("type")
		if definition, has := format.Get("json_schema"); has && kind.Kind == KindString && kind.Str == "json_schema" {
			schema, _ := definition.Get("schema")
			out = propertyOrders(out, schema, path("response_format", "json_schema", "schema"))
		}
	}
	tools, _ := body.Get("tools")
	if tools.Kind != KindArray {
		return out
	}
	for position, tool := range tools.Arr {
		function, _ := tool.Get("function")
		if function.Kind != KindObject {
			continue
		}
		parameters, _ := function.Get("parameters")
		at := append(path("tools"), Int(int64(position)), String("function"), String("parameters"))
		out = propertyOrders(out, parameters, at)
	}
	return out
}

func path(segments ...string) []Value {
	out := make([]Value, 0, len(segments)+4)
	for _, segment := range segments {
		out = append(out, String(segment))
	}
	return out
}

func extend(at []Value, more ...Value) []Value {
	return append(append(make([]Value, 0, len(at)+len(more)), at...), more...)
}

// propertyOrders walks schema-valued keywords only. An object inside an example, an enum
// value or a default is data, even when it has a member called "properties".
func propertyOrders(out []Value, schema Value, at []Value) []Value {
	if schema.Kind != KindObject {
		return out
	}
	if properties, ok := schema.Get("properties"); ok && properties.Kind == KindObject {
		names := Value{Kind: KindArray, Arr: []Value{}}
		for _, member := range properties.Obj {
			names.Arr = append(names.Arr, String(member.Key))
		}
		pair := []Value{{Kind: KindArray, Arr: extend(at)}, names}
		out = append(out, Value{Kind: KindArray, Arr: pair})
	}
	for _, keyword := range []string{"properties", "patternProperties", "$defs", "definitions", "dependentSchemas", "dependencies"} {
		children, _ := schema.Get(keyword)
		if children.Kind != KindObject {
			continue
		}
		names := make([]string, 0, len(children.Obj))
		for _, member := range children.Obj {
			names = append(names, member.Key)
		}
		sort.Strings(names)
		for _, name := range names {
			child, _ := children.Get(name)
			out = propertyOrders(out, child, extend(at, String(keyword), String(name)))
		}
	}
	for _, keyword := range []string{"allOf", "anyOf", "oneOf", "prefixItems", "items"} {
		children, _ := schema.Get(keyword)
		if children.Kind != KindArray {
			continue
		}
		for position, child := range children.Arr {
			out = propertyOrders(out, child, extend(at, String(keyword), Int(int64(position))))
		}
	}
	for _, keyword := range []string{
		"additionalItems", "additionalProperties", "contains", "contentSchema", "else", "if", "items",
		"not", "propertyNames", "then", "unevaluatedItems", "unevaluatedProperties",
	} {
		child, _ := schema.Get(keyword)
		out = propertyOrders(out, child, extend(at, String(keyword)))
	}
	return out
}

// ScopeInput identifies one keyed operation: the same key from another caller, owner, tenant
// or environment is a different operation.
type ScopeInput struct {
	Environment string
	Caller      string
	Owner       string
	// Tenant is the optional X-Omi-Tenant-Id; HasTenant false writes null.
	Tenant    string
	HasTenant bool
	Key       string
}

// ScopeDocument is the text whose SHA-256 names the operation's documents. It is
// json.dumps([environment, caller, owner, tenant, key], separators=(",", ":")).
func ScopeDocument(in ScopeInput) []byte {
	tenant := Null()
	if in.HasTenant {
		tenant = String(in.Tenant)
	}
	list := Value{Kind: KindArray, Arr: []Value{
		String(in.Environment), String(in.Caller), String(in.Owner), tenant, String(in.Key),
	}}
	out, err := Encode(list, Format{ASCII: true})
	if err != nil {
		// A list of strings and null always encodes.
		return []byte("[" + strconv.Quote(in.Key) + "]")
	}
	return out
}
