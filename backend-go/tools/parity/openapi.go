package main

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
)

// openAPI is a unit's slice of the Python app's OpenAPI document
// (parity/corpus/<unit>/openapi.json, written by `python -m testing.port_goldens openapi`).
// Checking each Go response against it catches a wrong shape on a field no case populated.
type openAPI struct {
	Paths      map[string]map[string]operation `json:"paths"`
	Components struct {
		Schemas map[string]map[string]any `json:"schemas"`
	} `json:"components"`
}

type operation struct {
	Responses map[string]struct {
		Content map[string]struct {
			Schema map[string]any `json:"schema"`
		} `json:"content"`
	} `json:"responses"`
}

// loadOpenAPI reads the unit's slice. A unit with none yet gets an empty document, which
// declares no operation and therefore checks nothing.
func loadOpenAPI(dir string) (*openAPI, error) {
	data, err := os.ReadFile(filepath.Join(dir, "openapi.json"))
	if os.IsNotExist(err) {
		return &openAPI{}, nil
	}
	if err != nil {
		return nil, err
	}
	var doc openAPI
	if err = decodeJSON(data, &doc); err != nil {
		return nil, fmt.Errorf("openapi.json: %w", err)
	}
	return &doc, nil
}

var templateSegment = regexp.MustCompile(`\\\{[^/]+?\\\}`)

func (o *openAPI) operation(method, path string) (operation, bool) {
	for template, operations := range o.Paths {
		pattern := "^" + templateSegment.ReplaceAllString(regexp.QuoteMeta(template), "[^/]+") + "$"
		if matched, err := regexp.MatchString(pattern, path); err != nil || !matched {
			continue
		}
		op, ok := operations[strings.ToLower(method)]
		return op, ok
	}
	return operation{}, false
}

// check adds a difference for a successful Go response whose status the document does not
// declare, and for every required field or declared type the body gets wrong. Error
// statuses raised by handlers are not declared by the Python app, so only their declared
// shapes (422) are checked.
func (o *openAPI) check(c *comparison, w when, got *outcome) {
	op, ok := o.operation(w.Method, w.Path)
	if !ok {
		return
	}
	response, declared := op.Responses[strconv.Itoa(got.Status)]
	c.leaves++
	if !declared {
		if got.Status >= 200 && got.Status < 300 {
			c.add("/openapi/status", kindStatus, "a declared status", got.Status)
		}
		return
	}
	if schema := response.Content["application/json"].Schema; len(schema) > 0 {
		o.validate(c, "/openapi/body", schema, got.Body, 0)
	}
}

// validate checks required fields and types. It reads the subset of JSON Schema the app
// emits: $ref, anyOf/oneOf/allOf, type, properties, required, items.
func (o *openAPI) validate(c *comparison, pointer string, schema map[string]any, value any, depth int) {
	if depth > 24 || len(schema) == 0 {
		return
	}
	if ref, ok := schema["$ref"].(string); ok {
		o.validate(c, pointer, o.Components.Schemas[ref[strings.LastIndex(ref, "/")+1:]], value, depth+1)
		return
	}
	for _, key := range []string{"anyOf", "oneOf"} {
		if options, ok := schema[key].([]any); ok {
			o.anyOf(c, pointer, options, value, depth)
			return
		}
	}
	if all, ok := schema["allOf"].([]any); ok {
		for _, option := range all {
			if sub, isSchema := option.(map[string]any); isSchema {
				o.validate(c, pointer, sub, value, depth+1)
			}
		}
	}
	c.leaves++
	if !typeAllows(schema["type"], value) {
		c.add(pointer, kindType, schema["type"], jsonType(value))
		return
	}
	switch v := value.(type) {
	case map[string]any:
		if required, ok := schema["required"].([]any); ok {
			for _, name := range required {
				if key, isText := name.(string); isText {
					if _, present := v[key]; !present {
						c.add(pointer+"/"+escapePointer(key), kindMissing, "required", nil)
					}
				}
			}
		}
		properties, hasProperties := schema["properties"].(map[string]any)
		for key, child := range v {
			if sub, ok := properties[key].(map[string]any); ok && hasProperties {
				o.validate(c, pointer+"/"+escapePointer(key), sub, child, depth+1)
			}
		}
	case []any:
		if items, ok := schema["items"].(map[string]any); ok {
			for i, child := range v {
				o.validate(c, pointer+"/"+strconv.Itoa(i), items, child, depth+1)
			}
		}
	}
}

// anyOf accepts the value when one option fits it without a difference.
func (o *openAPI) anyOf(c *comparison, pointer string, options []any, value any, depth int) {
	var firstTry *comparison
	for _, option := range options {
		sub, ok := option.(map[string]any)
		if !ok {
			continue
		}
		try := &comparison{}
		o.validate(try, pointer, sub, value, depth+1)
		if len(try.differences) == 0 {
			c.leaves += try.leaves
			return
		}
		if firstTry == nil {
			firstTry = try
		}
	}
	if firstTry != nil {
		c.leaves += firstTry.leaves
		c.differences = append(c.differences, firstTry.differences...)
	}
}

// typeAllows reports whether a JSON value has the schema's type. A schema with no type
// allows anything.
func typeAllows(declared, value any) bool {
	var names []string
	switch t := declared.(type) {
	case string:
		names = []string{t}
	case []any:
		for _, name := range t {
			if text, ok := name.(string); ok {
				names = append(names, text)
			}
		}
	default:
		return true
	}
	actual := jsonType(value)
	for _, name := range names {
		switch {
		case name == actual, name == "boolean" && actual == "bool":
			return true
		case name == "integer" && actual == "number":
			if n, ok := value.(json.Number); ok && !strings.ContainsAny(n.String(), ".eE") {
				return true
			}
		}
	}
	return false
}
