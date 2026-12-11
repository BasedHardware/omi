package rules

import (
	"bytes"
	"encoding/json"
	"testing"
)

type errorVector struct {
	Loc   []any  `json:"loc"`
	Type  string `json:"type"`
	Input any    `json:"input"`
}

// sameJSON reports whether a rule's echoed input encodes to the value FastAPI echoed.
func sameJSON(got, want any) bool {
	// encoding/json writes map keys in sorted order, so equal values encode to equal bytes.
	gotRaw, gotErr := json.Marshal(got)
	wantRaw, wantErr := json.Marshal(want)
	return gotErr == nil && wantErr == nil && bytes.Equal(gotRaw, wantRaw)
}

type validationVectors struct {
	Get []struct {
		URL    string        `json:"url"`
		Path   string        `json:"path"`
		Query  [][2]string   `json:"query"`
		Status int           `json:"status"`
		Errors []errorVector `json:"errors"`
	} `json:"get"`
	Post []struct {
		Body        string        `json:"body"`
		ContentType *string       `json:"content_type"`
		Status      int           `json:"status"`
		Errors      []errorVector `json:"errors"`
	} `json:"post"`
}

// routeErrors applies the parameter declarations of one Python route, as the unit's decode
// functions do, and returns the 422 entries.
func routeErrors(path string, query map[string][]string) []FieldError {
	size := IntParam{Required: true, Bounded: true, Min: 64, Max: 1280}
	switch path {
	case "/v1/static-map":
		_, pins := RequiredQuery("pins", query["pins"])
		size.Name = "width"
		_, width := QueryInt(size, query["width"])
		size.Name = "height"
		_, height := QueryInt(size, query["height"])
		_, theme := QueryLiteral("theme", query["theme"], []string{"light", "dark"}, "dark")
		return Collect(pins, width, height, theme)
	case "/v1/proactivity/feed":
		_, limit := QueryInt(IntParam{Name: "limit", Default: 20, Bounded: true, Min: 1, Max: 50}, query["limit"])
		return Collect(limit, QueryString("cursor", query["cursor"], 1024))
	case "/v1/jit/knowledge-ledger/mirror-snapshot":
		_, size := QueryInt(IntParam{Name: "page_size", Default: 50}, query["page_size"])
		return Collect(size)
	case "/v1/frame-requests/temporary/old-request/image":
		_, generation := QueryInt(IntParam{Name: "account_generation"}, query["account_generation"])
		return Collect(generation)
	case "/v1/flags":
		_, surface := QueryLiteral("surface", query["surface"], []string{"macos", "mobile", "web-app", "windows"}, "")
		return Collect(surface)
	}
	return []FieldError{{Type: "unknown path " + path}}
}

func sameErrors(got []FieldError, want []errorVector, ignoreOffset bool) bool {
	if len(got) != len(want) {
		return false
	}
	for i := range got {
		gotLoc := make([]any, len(got[i].Loc))
		for j, part := range got[i].Loc {
			if n, isInt := part.(int); isInt {
				part = float64(n)
			}
			gotLoc[j] = part
		}
		wantLoc := want[i].Loc
		if ignoreOffset && got[i].Type == "json_invalid" {
			gotLoc, wantLoc = gotLoc[:1], wantLoc[:1]
		}
		if got[i].Type != want[i].Type || !sameJSON(gotLoc, wantLoc) || !sameJSON(got[i].Input, want[i].Input) {
			return false
		}
	}
	return true
}

func TestQueryValidationMatchesFastAPIOnEveryVector(t *testing.T) {
	t.Parallel()
	for _, v := range readVectors[validationVectors](t, "validation.json").Get {
		query := map[string][]string{}
		for _, pair := range v.Query {
			query[pair[0]] = append(query[pair[0]], pair[1])
		}
		got := routeErrors(v.Path, query)
		if (len(got) == 0) != (v.Status == 200) || !sameErrors(got, v.Errors, false) {
			t.Errorf("%s:\n got %+v\nwant %d %+v", v.URL, got, v.Status, v.Errors)
		}
	}
}

func TestOutcomeBodyValidationMatchesFastAPIOnEveryVector(t *testing.T) {
	t.Parallel()
	for _, v := range readVectors[validationVectors](t, "validation.json").Post {
		got := ValidateOutcome(deref(v.ContentType), []byte(v.Body))
		// The syntax-error offset is the decoder's own (departure E8); status, type and the
		// first loc element are compared.
		if (len(got) == 0) != (v.Status == 200) || !sameErrors(got, v.Errors, true) {
			t.Errorf("body %q (%s):\n got %+v\nwant %d %+v", v.Body, deref(v.ContentType), got, v.Status, v.Errors)
		}
	}
}

func TestQueryIntRules(t *testing.T) {
	t.Parallel()
	bounded := IntParam{Name: "width", Required: true, Bounded: true, Min: 64, Max: 1280}
	cases := []struct {
		name      string
		param     IntParam
		values    []string
		wantValue int
		wantType  string
	}{
		{"the last value sent is the one read", bounded, []string{"1", "640"}, 640, ""},
		{"a default stands in for an absent optional parameter", IntParam{Name: "limit", Default: 20}, nil, 20, ""},
		{"an absent required parameter is missing", bounded, nil, 0, "missing"},
		{"an empty value is not a number", bounded, []string{""}, 0, "int_parsing"},
		{"a whole-number fraction is accepted", bounded, []string{"64.0"}, 64, ""},
		{"a real fraction is refused", bounded, []string{"64.5"}, 0, "int_parsing"},
		{"a value below the minimum is refused", bounded, []string{"63"}, 0, "greater_than_equal"},
		{"a value above the maximum is refused", bounded, []string{"1281"}, 0, "less_than_equal"},
		{"a number too long for an int is above any maximum", bounded, []string{"99999999999999999999"}, 0, "less_than_equal"},
		{"a long negative number is below any minimum", bounded, []string{"-99999999999999999999"}, 0, "greater_than_equal"},
		{"an unbounded parameter accepts a number of any size", IntParam{Name: "page_size"}, []string{"99999999999999999999"}, 0, ""},
		{"an unbounded parameter accepts a negative number", IntParam{Name: "page_size"}, []string{"-3"}, -3, ""},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			value, err := QueryInt(c.param, c.values)
			gotType := ""
			if err != nil {
				gotType = err.Type
			}
			if value != c.wantValue || gotType != c.wantType {
				t.Fatalf("QueryInt = %d, %q; want %d, %q", value, gotType, c.wantValue, c.wantType)
			}
		})
	}
}

func TestIsUUIDAcceptsTheFourFormsPydanticAccepts(t *testing.T) {
	t.Parallel()
	const id = "6f1c2a54-3f0e-4a57-9a3e-2b1f0c9d8e7a"
	for _, ok := range []string{id, "6F1C2A543F0E4A579A3E2B1F0C9D8E7A", "{" + id + "}", "urn:uuid:" + id} {
		if !IsUUID(ok) {
			t.Errorf("IsUUID(%q) = false, want true", ok)
		}
	}
	for _, bad := range []string{"", id[:35], id + "0", "6f1c2a543f0e-4a57-9a3e-2b1f0c9d8e7a", "g" + id[1:], "{" + id, "urn:uuid:"} {
		if IsUUID(bad) {
			t.Errorf("IsUUID(%q) = true, want false", bad)
		}
	}
}

func TestLiteralErrorNamesTheAllowedValues(t *testing.T) {
	t.Parallel()
	_, err := QueryLiteral("theme", []string{"blue"}, []string{"light", "dark"}, "dark")
	if err == nil || err.Msg != "Input should be 'light' or 'dark'" {
		t.Fatalf("error = %+v", err)
	}
	_, err = QueryLiteral("surface", []string{"x"}, []string{"macos", "mobile", "web-app", "windows"}, "")
	if err == nil || err.Msg != "Input should be 'macos', 'mobile', 'web-app' or 'windows'" {
		t.Fatalf("error = %+v", err)
	}
}
