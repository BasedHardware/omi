package gatewaypolicy

import (
	"bytes"
	"encoding/json"
	"fmt"
	"maps"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/gatewaypolicy/rules"
)

// The vector files under testdata/vectors are written by
// backend-go/parity/go_port_vectors/gateway_policy/generate_vectors.py, which calls the
// serving Python functions. Each test below feeds the inputs to the Go rule and compares
// the whole output with what Python returned.

const vectorSchema = "gateway-policy-vectors/v1"

// fields is one decoded JSON object from a vector.
type fields map[string]any

// cast reads a decoded JSON value as T; a value of another type reads as T's zero value.
func cast[T any](value any) T {
	typed, ok := value.(T)
	if !ok {
		var zero T
		return zero
	}
	return typed
}

func (f fields) str(key string) string {
	return cast[string](f[key])
}

func (f fields) num(key string) int64 {
	value, err := cast[json.Number](f[key]).Int64()
	if err != nil {
		return 0
	}
	return value
}

func (f fields) flag(key string) bool {
	return cast[bool](f[key])
}

func (f fields) obj(key string) fields {
	return cast[map[string]any](f[key])
}

func (f fields) list(key string) []any {
	return cast[[]any](f[key])
}

// isNumber reports whether the field holds a number rather than null.
func (f fields) isNumber(key string) bool {
	_, ok := f[key].(json.Number)
	return ok
}

type vector struct {
	ID  string `json:"id"`
	In  any    `json:"in"`
	Out any    `json:"out"`
}

type vectorDocument struct {
	Schema  string               `json:"schema"`
	Rule    string               `json:"rule"`
	Python  []string             `json:"python"`
	Seed    json.Number          `json:"seed"`
	Routes  map[string]wireRoute `json:"routes"`
	Vectors []vector             `json:"vectors"`
}

// world is the compiled configuration plus the synthetic routes of one vector file.
type world struct {
	snapshot *Snapshot
	config   rules.Config
	routes   map[string]rules.Route
}

func (w world) lane(id string) rules.Lane {
	return w.config.Lanes[id]
}

func (w world) resolved(active, lastKnownGood string) rules.Resolved {
	route := w.routes[active]
	return rules.Resolved{Lane: w.lane(route.LaneID), Active: route, LastKnownGood: w.routes[lastKnownGood]}
}

func noSwitches(string) (string, bool) {
	return "", false
}

func loadCompiled(t *testing.T) *Snapshot {
	t.Helper()
	snapshot, err := Load(Compiled(), noSwitches)
	if err != nil {
		t.Fatalf("the compiled configuration does not load: %v", err)
	}
	return snapshot
}

// expand replaces the generator's {"$repeat": [unit, count]} marker with the long string
// it stands for.
func expand(value any) any {
	switch typed := value.(type) {
	case []any:
		for index, item := range typed {
			typed[index] = expand(item)
		}
	case map[string]any:
		if repeat, ok := typed["$repeat"].([]any); ok && len(typed) == 1 && len(repeat) == 2 {
			return strings.Repeat(cast[string](repeat[0]), int(fields{"n": repeat[1]}.num("n")))
		}
		for key, item := range typed {
			typed[key] = expand(item)
		}
	}
	return value
}

func readVectors(t *testing.T, name string) (vectorDocument, world) {
	t.Helper()
	data, err := os.ReadFile(filepath.Join("testdata", "vectors", name+".json"))
	if err != nil {
		t.Fatalf("read vectors: %v", err)
	}
	var document vectorDocument
	decoder := json.NewDecoder(bytes.NewReader(data))
	decoder.UseNumber()
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(&document); err != nil {
		t.Fatalf("decode %s: %v", name, err)
	}
	if document.Schema != vectorSchema || document.Rule != name || len(document.Python) == 0 {
		t.Fatalf("%s: schema %q rule %q with %d Python sources", name, document.Schema, document.Rule, len(document.Python))
	}
	snapshot := loadCompiled(t)
	w := world{snapshot: snapshot, config: snapshot.Config(), routes: map[string]rules.Route{}}
	maps.Copy(w.routes, w.config.Routes)
	c := &converter{}
	for id, wire := range document.Routes {
		w.routes[id] = c.route(wire)
	}
	if c.err != nil {
		t.Fatalf("%s: synthetic route: %v", name, c.err)
	}
	return document, w
}

// plain turns the Go values a test builds into the dynamic JSON values vectors hold.
func plain(value any) any {
	switch typed := value.(type) {
	case nil, bool, string, json.Number:
		return typed
	case int:
		return json.Number(fmt.Sprint(typed))
	case int64:
		return json.Number(fmt.Sprint(typed))
	case []string:
		out := make([]any, 0, len(typed))
		for _, item := range typed {
			out = append(out, item)
		}
		return out
	case []bool:
		out := make([]any, 0, len(typed))
		for _, item := range typed {
			out = append(out, item)
		}
		return out
	case []any:
		out := make([]any, 0, len(typed))
		for _, item := range typed {
			out = append(out, plain(item))
		}
		return out
	case fields:
		return plain(map[string]any(typed))
	case map[string]any:
		out := make(map[string]any, len(typed))
		for key, item := range typed {
			out[key] = plain(item)
		}
		return out
	}
	return fmt.Sprintf("<unsupported %T>", value)
}

func canonical(value any) string {
	return rules.EncodeJSON(plain(value), rules.JSONStyle{Compact: true, ASCII: true})
}

func clip(text string) string {
	const limit = 900
	if len(text) > limit {
		return text[:limit] + "…"
	}
	return text
}

const shownMismatches = 5

// runVectors compares rule's output with Python's for every vector in a file. minimum
// guards against a file that was truncated or regenerated to nothing.
func runVectors(t *testing.T, name string, minimum int, rule func(w world, in fields) fields) {
	t.Helper()
	document, w := readVectors(t, name)
	if len(document.Vectors) < minimum {
		t.Fatalf("%s: %d vectors, want at least %d", name, len(document.Vectors), minimum)
	}
	failed := 0
	for _, v := range document.Vectors {
		in := cast[map[string]any](expand(v.In))
		want := canonical(expand(v.Out))
		got := canonical(rule(w, in))
		if got == want {
			continue
		}
		failed++
		if failed <= shownMismatches {
			t.Errorf("%s %s\n  in   %s\n  got  %s\n  want %s", name, v.ID, clip(canonical(in)), clip(got), clip(want))
		}
	}
	if failed > 0 {
		t.Errorf("%s: %d of %d vectors differ from Python", name, failed, len(document.Vectors))
	}
}

func rejected(r *rules.Rejection) fields {
	return fields{"rejection": fields{
		"code": string(r.Code), "failure_class": string(r.FailureClass), "param": r.Param, "message": r.Message,
	}}
}

func failureClass(t *testing.T, name string) rules.FailureClass {
	t.Helper()
	class, ok := rules.ParseFailureClass(name)
	if !ok {
		t.Fatalf("vector names an unknown failure class %q", name)
	}
	return class
}

func sortedKeys(object map[string]any) []string {
	keys := make([]string, 0, len(object))
	for key := range object {
		keys = append(keys, key)
	}
	slices.Sort(keys)
	return keys
}

// envLookup is the switch lookup for a vector's "env" object.
func envLookup(env fields) Lookup {
	return func(name string) (string, bool) {
		value, set := env[name].(string)
		return value, set
	}
}

func switchesFor(t *testing.T, w world, env fields) rules.Switches {
	t.Helper()
	switches, err := ParseSwitches(w.config, envLookup(env))
	if err != nil {
		t.Fatalf("vector switches %v: %v", env, err)
	}
	return switches
}
