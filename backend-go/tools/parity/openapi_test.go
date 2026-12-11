package main

import (
	"os"
	"path/filepath"
	"testing"
)

const sampleOpenAPI = `{
  "paths": {"/v1/items/{item_id}": {"get": {"responses": {
    "200": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/Item"}}}},
    "422": {"content": {"application/json": {"schema": {"type": "object", "required": ["detail"]}}}}
  }}}},
  "components": {"schemas": {
    "Item": {"type": "object", "required": ["id", "tags"], "properties": {
      "id": {"type": "string"},
      "count": {"type": "integer"},
      "tags": {"type": "array", "items": {"type": "string"}},
      "note": {"anyOf": [{"type": "string"}, {"type": "null"}]}
    }}
  }}
}`

func TestOpenAPICheckHoldsAGoResponseToTheDeclaredStatusFieldsAndTypes(t *testing.T) {
	t.Parallel()
	var doc openAPI
	if err := decodeJSON([]byte(sampleOpenAPI), &doc); err != nil {
		t.Fatal(err)
	}
	get := when{Method: "GET", Path: "/v1/items/i-1"}
	cases := []struct{ name, response, pointer, kind string }{
		{"conforming", `{"status": 200, "body": {"id": "i-1", "tags": ["a"], "count": 2, "note": null, "extra": true}}`, "", ""},
		{"missing required field", `{"status": 200, "body": {"id": "i-1"}}`, "/openapi/body/tags", kindMissing},
		{"wrong field type", `{"status": 200, "body": {"id": 7, "tags": []}}`, "/openapi/body/id", kindType},
		{"wrong item type", `{"status": 200, "body": {"id": "i", "tags": ["a", 2]}}`, "/openapi/body/tags/1", kindType},
		{"a float where an integer is declared", `{"status": 200, "body": {"id": "i", "tags": [], "count": 2.5}}`, "/openapi/body/count", kindType},
		{"neither option of anyOf", `{"status": 200, "body": {"id": "i", "tags": [], "note": 3}}`, "/openapi/body/note", kindType},
		{"a success status the app never declares", `{"status": 201, "body": {}}`, "/openapi/status", kindStatus},
		{"an error status raised by a handler is not declared and not checked", `{"status": 404, "body": {"detail": "x"}}`, "", ""},
		{"declared validation error shape", `{"status": 422, "body": {"oops": 1}}`, "/openapi/body/detail", kindMissing},
	}
	for _, c := range cases {
		compared := &comparison{}
		doc.check(compared, get, outcomeOf(t, c.response))
		pointer, kind := "", ""
		if len(compared.differences) > 0 {
			pointer, kind = compared.differences[0].Pointer, compared.differences[0].Kind
		}
		if pointer != c.pointer || kind != c.kind {
			t.Errorf("%s: %s %s, want %q %q", c.name, pointer, kind, c.pointer, c.kind)
		}
	}
	other := &comparison{}
	doc.check(other, when{Method: "POST", Path: "/v1/other"}, outcomeOf(t, `{"status": 200, "body": 1}`))
	(&openAPI{}).check(other, get, outcomeOf(t, `{"status": 299}`))
	if len(other.differences) != 0 {
		t.Errorf("a route the slice does not hold was checked: %+v", other.differences)
	}
}

// Python's own recorded responses must satisfy Python's own OpenAPI slice. If one does not,
// the checker misreads the document, and it would fail a faithful Go draft the same way.
func TestRecordedPythonResponsesSatisfyTheirUnitsOpenAPISlice(t *testing.T) {
	t.Parallel()
	tr, err := findTree(".")
	if err != nil {
		t.Fatal(err)
	}
	slices, err := filepath.Glob(tr.goPath("parity/corpus/*/openapi.json"))
	if err != nil {
		t.Fatal(err)
	}
	for _, slice := range slices {
		dir := filepath.Dir(slice)
		doc, err := loadOpenAPI(dir)
		if err != nil {
			t.Fatal(err)
		}
		corp, err := loadCorpus(dir)
		if err != nil {
			t.Fatal(err)
		}
		checked := 0
		for _, one := range corp.recorded() {
			compared := &comparison{}
			doc.check(compared, one.When, one.Then)
			checked += compared.leaves
			for _, d := range compared.differences {
				t.Errorf("%s/%s: Python's own response fails its slice at %s (%s)", filepath.Base(dir), one.ID, d.Pointer, d.Kind)
			}
		}
		if len(corp.recorded()) > 0 && checked == 0 {
			t.Errorf("%s: the slice matched no recorded case's route", filepath.Base(dir))
		}
	}
	if _, err := os.Stat(tr.goPath("parity/corpus")); err != nil {
		t.Fatal(err)
	}
}
