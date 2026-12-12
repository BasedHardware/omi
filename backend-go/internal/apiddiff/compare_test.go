package apiddiff

import (
	"slices"
	"testing"
)

func TestCompareCacheControl(t *testing.T) {
	if got := Compare(Response{CacheControl: "no-store"}, Response{}); !slices.Equal(got, []string{"cache_control"}) {
		t.Fatalf("missing cache-control: %v", got)
	}
}

func TestCompare(t *testing.T) {
	for _, tc := range []struct {
		a, b string
		want []string
	}{
		{`{"b":2,"a":[1.0]}`, `{"a":[1e0],"b":2}`, nil},
		{`{"x":null}`, `{}`, []string{"/x: null vs missing"}},
		{`{"a/b~":true}`, `{"a/b~":1}`, []string{"/a~1b~0: bool vs int"}},
		{`{"z":1,"a":[null]}`, `{"z":1.0,"a":[{}]}`, []string{"/a/0: null vs {}", "/z: int vs float"}},
		{"9007199254740993", "9007199254740992", []string{": int value"}},
		{"{} []", "{}", []string{"invalid_json"}},
	} {
		a := Response{Media: "application/json", Body: []byte(tc.a)}
		b := Response{Media: "application/json", Body: []byte(tc.b)}
		if got := Compare(a, b); !slices.Equal(got, tc.want) {
			t.Errorf("%s vs %s: %v", tc.a, tc.b, got)
		}
	}
}

func TestPercentiles(t *testing.T) {
	results := make([]Result, 101)
	for i := range 100 {
		results[i].Python.Micros = 10
		results[i].Go.Micros = int64(100 - i)
	}
	results[100].Go.Error = "timeout"
	results[100].Differences = []string{"request_error"}
	r := Summarize([]Route{{}}, results)
	if !slices.Equal(r.Routes[0].Delta, []int64{40, 85, 89}) || r.Failed != 1 || r.Routes[0].Samples != 100 {
		t.Fatal(r.Routes)
	}
}

func TestTextNumbersCompareAsBytes(t *testing.T) {
	a := Response{Media: "text/plain", Body: []byte("1.0")}
	b := Response{Media: "text/plain", Body: []byte("1e0")}
	if got := Compare(a, b); !slices.Equal(got, []string{"body"}) {
		t.Fatal(got)
	}
}

func TestRetiredRouteRequiresNoStore(t *testing.T) {
	python := Response{Status: 410, CacheControl: "no-store"}
	if got := Compare(python, Response{Status: 410}); !slices.Equal(got, []string{"cache_control"}) {
		t.Fatal(got)
	}
}
