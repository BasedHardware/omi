package rules

import (
	"fmt"
	"slices"
	"strings"
	"testing"
)

func kinds(violations []Violation) []string {
	out := make([]string, 0, len(violations))
	for _, v := range violations {
		out = append(out, fmt.Sprint(v.Loc...)+":"+v.Type)
	}
	return out
}

func TestRequestBodiesAreRefusedLikeThePythonModels(t *testing.T) {
	t.Parallel()
	create := func(raw string) []Violation { _, v := DecodeCreate([]byte(raw)); return v }
	update := func(raw string) []Violation { _, v := DecodeUpdate([]byte(raw)); return v }
	bulk := func(raw string) []Violation { _, v := DecodeBulkMove([]byte(raw)); return v }
	reorder := func(raw string) []Violation { _, v := DecodeReorder([]byte(raw)); return v }
	move := func(raw string) []Violation { _, v := DecodeMove([]byte(raw)); return v }
	many := `["` + strings.Repeat(`x","`, MaxBulkMove) + `x"]`
	cases := []struct {
		name   string
		decode func(string) []Violation
		raw    string
		want   []string
	}{
		{"an empty body is missing", create, ``, []string{"body:missing"}},
		{"a null request body is missing", update, ` null `, []string{"body:missing"}},
		{"create reports errors in model order", create, `{"color":2,"name":""}`, []string{"bodyname:string_too_short", "bodycolor:string_type"}},
		{"a zero fractional part is accepted in a patch", update, `{"order":"12.00"}`, nil},
		{"broken JSON is refused", create, `{"name":`, []string{"body:json_invalid"}},
		{"a list is not a request object", create, `[]`, []string{"body:model_attributes_type"}},
		{"create needs a name", create, `{}`, []string{"bodyname:missing"}},
		{"a null name is not a string", create, `{"name":null}`, []string{"bodyname:string_type"}},
		{"an empty name is too short", create, `{"name":""}`, []string{"bodyname:string_too_short"}},
		{"a 101-character name is too long", create, `{"name":"` + strings.Repeat("a", 101) + `"}`, []string{"bodyname:string_too_long"}},
		{"a 501-character description is too long", create, `{"name":"a","description":"` + strings.Repeat("a", 501) + `"}`, []string{"bodydescription:string_too_long"}},
		{"a numeric colour is not a string", create, `{"name":"a","color":5}`, []string{"bodycolor:string_type"}},
		{"unknown fields are ignored", create, `{"name":"a","x":1}`, nil},
		{"update accepts an empty object", update, `{}`, nil},
		{"update refuses an empty name", update, `{"name":""}`, []string{"bodyname:string_too_short"}},
		{"update refuses a fractional order", update, `{"order":1.5}`, []string{"bodyorder:int_from_float"}},
		{"update refuses a word as order", update, `{"order":"two"}`, []string{"bodyorder:int_parsing"}},
		{"update refuses a list as order", update, `{"order":[1]}`, []string{"bodyorder:int_type"}},
		{"move accepts no folder", move, `{}`, nil},
		{"move refuses a numeric folder id", move, `{"folder_id":7}`, []string{"bodyfolder_id:string_type"}},
		{"bulk move needs the id list", bulk, `{}`, []string{"bodyconversation_ids:missing"}},
		{"bulk move refuses a string for the list", bulk, `{"conversation_ids":"a"}`, []string{"bodyconversation_ids:list_type"}},
		{"bulk move names the bad item", bulk, `{"conversation_ids":["a",3]}`, []string{"bodyconversation_ids1:string_type"}},
		{"bulk move refuses more ids than one transaction can move", bulk, `{"conversation_ids":` + many + `}`, []string{"bodyconversation_ids:too_long"}},
		{"reorder refuses an empty list", reorder, `{"folder_ids":[]}`, []string{"bodyfolder_ids:too_short"}},
		{"reorder refuses an id named twice", reorder, `{"folder_ids":["a","a"]}`, []string{"bodyfolder_ids:value_error"}},
		{"reorder refuses 101 ids", reorder, `{"folder_ids":["` + strings.Repeat(`x","`, 100) + `y"]}`, []string{"bodyfolder_ids:too_long"}},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			if got := kinds(tc.decode(tc.raw)); !slices.Equal(got, tc.want) && (len(got) != 0 || len(tc.want) != 0) {
				t.Fatalf("violations = %v, want %v", got, tc.want)
			}
		})
	}
}

func TestDecodedRequestsCarryWhatWasSent(t *testing.T) {
	t.Parallel()
	draft, violations := DecodeCreate([]byte(`{"name":"Trips","description":null,"icon":"✈️"}`))
	if violations != nil || draft.Name != "Trips" || draft.Description != nil || draft.Color != nil || *draft.Icon != "✈️" {
		t.Fatalf("unexpected draft %+v %v", draft, violations)
	}
	patch, violations := DecodeUpdate([]byte(`{"name":null,"description":null,"order":"3"}`))
	if violations != nil || patch.Name != nil || !patch.DescriptionSent || patch.Description != nil || *patch.Order != 3 {
		t.Fatalf("a null name is not sent, a null description clears, a decimal string is an order: %+v %v", patch, violations)
	}
	patch, _ = DecodeUpdate([]byte(`{"order":2.0}`))
	if patch.DescriptionSent || *patch.Order != 2 {
		t.Fatalf("unexpected patch %+v", patch)
	}
	if target, _ := DecodeMove([]byte(`{"folder_id":null}`)); target != nil || TargetID(target) != "" {
		t.Fatal("a null folder id means no folder")
	}
	if target, _ := DecodeMove([]byte(`{"folder_id":""}`)); target == nil || TargetID(target) != "" {
		t.Fatal("an empty folder id means no folder and is kept as sent")
	}
	if target, _ := DecodeMove([]byte(`{"folder_id":"f1"}`)); TargetID(target) != "f1" {
		t.Fatal("the folder id is carried")
	}
	ids, violations := DecodeBulkMove([]byte(`{"conversation_ids":["a","b","a"]}`))
	if violations != nil || !slices.Equal(ids, []string{"a", "b", "a"}) {
		t.Fatalf("bulk ids keep order and repeats: %v %v", ids, violations)
	}
	if ids, violations := DecodeBulkMove([]byte(`{"conversation_ids":[]}`)); violations != nil || len(ids) != 0 {
		t.Fatal("an empty bulk move is valid")
	}
}

func TestPagingDefaultsAndBounds(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name                   string
		limit, offset, include []string
		want                   Page
		refused                []string
	}{
		{"defaults", nil, nil, nil, Page{Limit: 100}, nil},
		{"given values", []string{"1000"}, []string{"5"}, []string{"true"}, Page{Limit: 1000, Offset: 5, IncludeDiscarded: true}, nil},
		{"integer strings", []string{"1_000"}, []string{"05.00"}, nil, Page{Limit: 1000, Offset: 5}, nil},
		{"invalid separator", []string{"1__0"}, nil, nil, Page{Limit: 100}, []string{"querylimit:int_parsing"}},
		{"fractional limit", []string{"1.01"}, nil, nil, Page{Limit: 100}, []string{"querylimit:int_parsing"}},
		{"a limit of 0 is below the minimum", []string{"0"}, nil, nil, Page{Limit: 100}, []string{"querylimit:greater_than_equal"}},
		{"a limit of 1001 is above the maximum", []string{"1001"}, nil, nil, Page{Limit: 100}, []string{"querylimit:less_than_equal"}},
		{"a negative offset is refused", nil, []string{"-1"}, nil, Page{Limit: 100}, []string{"queryoffset:greater_than_equal"}},
		{"a word is not a limit", []string{"ten"}, nil, nil, Page{Limit: 100}, []string{"querylimit:int_parsing"}},
		{"a word is not a flag", nil, nil, []string{"maybe"}, Page{Limit: 100}, []string{"queryinclude_discarded:bool_parsing"}},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			page, violations := DecodePage(tc.limit, tc.offset, tc.include)
			if page != tc.want || (len(tc.refused) != 0 || len(violations) != 0) && !slices.Equal(kinds(violations), tc.refused) {
				t.Fatalf("page = %+v %v, want %+v %v", page, kinds(violations), tc.want, tc.refused)
			}
		})
	}
}
