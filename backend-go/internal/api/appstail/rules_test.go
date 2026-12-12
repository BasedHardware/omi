package appstail

import (
	"testing"
)

func TestPublicReview(t *testing.T) {
	for _, tc := range []struct {
		name                                 string
		private, approved, changed, callback bool
		status                               string
	}{
		{"unchanged", false, true, false, true, ""},
		{"reconnect", false, true, true, true, "under-review"},
		{"refresh", false, true, true, false, "under-review"},
		{"private", true, false, true, false, ""},
	} {
		t.Run(tc.name, func(t *testing.T) {
			old := []data{{"name": "tool", "parameters": `{"b":2, "a":1}`}}
			next := []data{{"name": "tool", "parameters": `{"a":1,"b":2}`}}
			if tc.changed {
				next[0]["name"] = "other"
			}
			ch := Change{Before: data{"approved": tc.approved, "private": tc.private, "chat_tools": old}, Fields: data{"chat_tools": next}}
			review(&ch, tc.callback)
			if str(ch.Fields, "status") != tc.status || tc.status != "" && ch.Fields["approved"] != false {
				t.Fatal(ch.Fields)
			}
		})
	}
}

func TestRecursiveRedaction(t *testing.T) {
	nested := data{"code_verifier": "hidden", "label": "visible"}
	d := data{"access_token": "hidden", "external_integration": data{"steps": []any{nested}}}
	redact(d)
	if d["access_token"] != nil || nested["code_verifier"] != nil || nested["label"] != "visible" {
		t.Fatal("redaction failed")
	}
}
