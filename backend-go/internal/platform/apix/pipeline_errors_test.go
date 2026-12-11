package apix_test

import (
	"context"
	"errors"
	"net/http"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func failing(err error) apix.HandlerFunc {
	return func(context.Context, apix.Call, apix.Input) (apix.Output, error) { return apix.Output{}, err }
}

func answering(out apix.Output) apix.HandlerFunc {
	return func(context.Context, apix.Call, apix.Input) (apix.Output, error) { return out, nil }
}

// D3 and A6. An adapter fault the handler did not classify is a 500 with reason unknown,
// counted exactly once. Python answers the same words as text/plain
// (Starlette's ServerErrorMiddleware; recorded as fastapi.unhandled); Go sends them in the
// JSON envelope every other error uses.
func TestD3InjectedAdapterFaultIsUnknownCountedOnce(t *testing.T) {
	t.Parallel()
	v := loadVectors(t)
	fault := errors.New("firestore: rpc error for users/uid-test-1: connection reset")
	b := newBench(t, unitOf(route("POST", "/v1/things/{id}", userPolicy(), failing(fault))))
	got := b.do(t, request{method: "POST", path: "/v1/things/7", uid: testUID})

	python := v.FastAPI["unhandled"]
	if got.Code != python.Status || !sameBody(t, got.Body.Bytes(), detailOf(python.Body)) {
		t.Fatalf("got %d %s; Python sends %d %v", got.Code, got.Body, python.Status, python.Body)
	}
	if got.Header().Get("Content-Type") != "application/json" {
		t.Fatalf("content type %q", got.Header().Get("Content-Type"))
	}
	if n := b.requests(t, "things", "/v1/things/{id}", "POST", "5xx", apix.ReasonUnknown); n != 1 {
		t.Fatalf("unknown counted %v times, want exactly 1", n)
	}
	if n := b.seriesWithReason(t, apix.ReasonUnknown); n != 1 {
		t.Fatalf("%d series carry reason unknown", n)
	}
	if n := b.counter(t, "omi_api_requests_total", map[string]string{"unit": "things"}); n != 1 {
		t.Fatalf("the request was counted under another reason too")
	}
	if strings.Contains(got.Body.String(), "firestore") || strings.Contains(b.logs.String(), "connection reset") {
		t.Fatal("the fault's text reached the client or the log")
	}
}

func TestDeclaredReasonIsServedWithItsStatusDetailAndHeader(t *testing.T) {
	t.Parallel()
	refusal := &apix.Error{Status: 404, Reason: reasonNotFound, Detail: "Thing not found", Header: map[string]string{"X-Omi-Has-More": "false"}}
	b := newBench(t, unitOf(route("GET", "/v1/things/{id}", userPolicy(), failing(refusal))))
	got := b.do(t, request{method: "GET", path: "/v1/things/7", uid: testUID})
	if got.Code != http.StatusNotFound || !sameBody(t, got.Body.Bytes(), detailOf("Thing not found")) {
		t.Fatalf("got %d %s", got.Code, got.Body)
	}
	if got.Header().Get("X-Omi-Has-More") != "false" {
		t.Fatal("the error's header was dropped")
	}
	if n := b.requests(t, "things", "/v1/things/{id}", "GET", "4xx", reasonNotFound); n != 1 {
		t.Fatalf("thing_not_found counted %v times", n)
	}
	// A wrapped *Error is still the handler's answer.
	wrapped := newBench(t, unitOf(route("GET", "/v1/things/{id}", userPolicy(), failing(errors.Join(errors.New("context"), refusal)))))
	if got := wrapped.do(t, request{method: "GET", path: "/v1/things/7", uid: testUID}); got.Code != http.StatusNotFound {
		t.Fatalf("a wrapped *Error answered %d", got.Code)
	}
}

// D3: a reason the unit emits without declaring is served, and counted as unknown so the
// one alert covers it.
func TestD3UndeclaredReasonIsServedAndCountedUnknown(t *testing.T) {
	t.Parallel()
	refusal := &apix.Error{Status: 409, Reason: "thing_surprise", Detail: "Surprise"}
	b := newBench(t, unitOf(route("POST", "/v1/things/{id}", userPolicy(), failing(refusal))))
	got := b.do(t, request{method: "POST", path: "/v1/things/7", uid: testUID})
	if got.Code != http.StatusConflict || !sameBody(t, got.Body.Bytes(), detailOf("Surprise")) {
		t.Fatalf("got %d %s", got.Code, got.Body)
	}
	if n := b.requests(t, "things", "/v1/things/{id}", "POST", "4xx", apix.ReasonUnknown); n != 1 {
		t.Fatalf("unknown counted %v times", n)
	}
	if n := b.seriesWithReason(t, "thing_surprise"); n != 0 {
		t.Fatal("an undeclared reason became a metric label")
	}
	lines := b.logs.lines(t)
	if len(lines) != 1 || lines[0]["undeclared_reason"] != true {
		t.Fatalf("the log line does not flag the undeclared reason: %v", lines)
	}
}

func TestAnErrorWithANonErrorStatusIs500(t *testing.T) {
	t.Parallel()
	for _, status := range []int{0, 200, 302, 399, 600} {
		b := newBench(t, unitOf(route("GET", "/v1/things/{id}", userPolicy(),
			failing(&apix.Error{Status: status, Reason: reasonNotFound, Detail: "x"}))))
		got := b.do(t, request{method: "GET", path: "/v1/things/7", uid: testUID})
		if got.Code != http.StatusInternalServerError {
			t.Errorf("an *Error with status %d answered %d", status, got.Code)
		}
		if n := b.requests(t, "things", "/v1/things/{id}", "GET", "5xx", apix.ReasonUnknown); n != 1 {
			t.Errorf("status %d: unknown counted %v times", status, n)
		}
	}
}

func TestPanicIs500ReportedOnceWithoutItsValue(t *testing.T) {
	t.Parallel()
	handler := func(context.Context, apix.Call, apix.Input) (apix.Output, error) {
		panic("transcript of uid-test-1: private words")
	}
	b := newBench(t, unitOf(route("POST", "/v1/things/{id}", userPolicy(), handler)))
	got := b.do(t, request{method: "POST", path: "/v1/things/7", uid: testUID})
	if got.Code != http.StatusInternalServerError || !sameBody(t, got.Body.Bytes(), detailOf("Internal Server Error")) {
		t.Fatalf("got %d %s", got.Code, got.Body)
	}
	if n := b.requests(t, "things", "/v1/things/{id}", "POST", "5xx", apix.ReasonPanic); n != 1 {
		t.Fatalf("panic counted %v times", n)
	}
	lines := b.logs.lines(t)
	if len(lines) != 1 {
		t.Fatalf("the panic was reported %d times", len(lines))
	}
	if stack, isText := lines[0]["stack"].(string); !isText || !strings.Contains(stack, "goroutine") {
		t.Fatalf("the line carries no stack: %v", lines[0])
	}
	if strings.Contains(b.logs.String(), "private words") || strings.Contains(b.logs.String(), testUID) {
		t.Fatal("the panic value was logged")
	}
	if inflight := b.inflight(t); inflight != 0 {
		t.Fatalf("inflight = %v after a panic", inflight)
	}
}

func TestABodyThatDoesNotMarshalIs500(t *testing.T) {
	t.Parallel()
	b := newBench(t, unitOf(route("GET", "/v1/things/{id}", userPolicy(), answering(apix.Output{Body: make(chan int)}))))
	got := b.do(t, request{method: "GET", path: "/v1/things/7", uid: testUID})
	if got.Code != http.StatusInternalServerError || !sameBody(t, got.Body.Bytes(), detailOf("Internal Server Error")) {
		t.Fatalf("got %d %s", got.Code, got.Body)
	}
	if n := b.requests(t, "things", "/v1/things/{id}", "GET", "5xx", apix.ReasonUnknown); n != 1 {
		t.Fatalf("unknown counted %v times", n)
	}
}

func TestOutputStatusHeaderAndBodyAreServedAsGiven(t *testing.T) {
	t.Parallel()
	created := apix.Output{Status: 201, Body: map[string]string{"text": "<a&b>"}, Header: map[string]string{"X-Omi-Has-More": "true"}}
	b := newBench(t, unitOf(
		route("POST", "/v1/things", userPolicy(), answering(created)),
		route("DELETE", "/v1/things/{id}", userPolicy(), answering(apix.Output{Status: 204})),
	))
	got := b.do(t, request{method: "POST", path: "/v1/things", uid: testUID})
	// Starlette's JSONResponse does not escape <, > or &; neither does the shell.
	if got.Code != http.StatusCreated || got.Body.String() != `{"text":"<a&b>"}` {
		t.Fatalf("got %d %s", got.Code, got.Body)
	}
	if got.Header().Get("X-Omi-Has-More") != "true" || got.Header().Get("Content-Type") != "application/json" {
		t.Fatalf("headers = %v", got.Header())
	}
	none := b.do(t, request{method: "DELETE", path: "/v1/things/7", uid: testUID})
	if none.Code != http.StatusNoContent || none.Body.Len() != 0 || none.Header().Get("Content-Type") != "" {
		t.Fatalf("got %d %q %v", none.Code, none.Body, none.Header())
	}
}

// Reproduces FastAPI's request validation responses (fastapi/exception_handlers.py,
// recorded as fastapi.missing_body and fastapi.wrong_type): a decode function builds them
// with apix.Invalid and the shell sends FastAPI's list shape.
func TestInvalidMatchesFastAPIsValidationErrors(t *testing.T) {
	t.Parallel()
	v := loadVectors(t)
	cases := map[string]*apix.Error{
		"missing_body": apix.Invalid(apix.Issue{Type: "missing", Loc: []any{"body"}, Msg: "Field required"}),
		"wrong_type": apix.Invalid(apix.Issue{
			Type: "int_parsing", Loc: []any{"body", "a"}, Input: "z",
			Msg: "Input should be a valid integer, unable to parse string as an integer",
		}),
	}
	for name, refusal := range cases {
		python := v.FastAPI[name]
		b := newBench(t, unitOf(route("POST", "/v1/things", userPolicy(), failing(refusal))))
		got := b.do(t, request{method: "POST", path: "/v1/things", uid: testUID, body: `{"a":"z"}`})
		if got.Code != python.Status || !sameBody(t, got.Body.Bytes(), python.Body) {
			t.Errorf("%s: got %d %s", name, got.Code, got.Body)
		}
		if n := b.requests(t, "things", "/v1/things", "POST", "4xx", apix.ReasonInvalidRequest); n != 1 {
			t.Errorf("%s: invalid_request counted %v times", name, n)
		}
	}
}

// A9. Reproduces FastAPI's json_invalid response (recorded as fastapi.bad_json) except its
// ctx.error, which is the Python decoder's own message and has no Go equivalent.
func TestA9BadJSONIsFastAPIs422WithoutTheDecoderText(t *testing.T) {
	t.Parallel()
	v := loadVectors(t)
	python := v.FastAPI["bad_json"]
	b := newBench(t, unitOf(route("POST", "/v1/things", userPolicy(), failing(apix.BadJSON(6)))))
	got := b.do(t, request{method: "POST", path: "/v1/things", uid: testUID, body: `{"a": nope}`})
	want, ok := python.Body.(map[string]any)
	if !ok {
		t.Fatalf("recorded body is %T", python.Body)
	}
	issues, isList := want["detail"].([]any)
	if !isList || len(issues) != 1 {
		t.Fatalf("recorded detail is %v", want["detail"])
	}
	issue, isMap := issues[0].(map[string]any)
	if !isMap || issue["ctx"] == nil {
		t.Fatal("Python no longer sends ctx: A9 is no longer a departure, delete it")
	}
	delete(issue, "ctx")
	if got.Code != python.Status || !sameBody(t, got.Body.Bytes(), want) {
		t.Fatalf("got %d %s", got.Code, got.Body)
	}
	if n := b.requests(t, "things", "/v1/things", "POST", "4xx", apix.ReasonBadJSON); n != 1 {
		t.Fatalf("bad_json counted %v times", n)
	}
}

// Reproduces Starlette's 404 and 405 (starlette/routing.py Router.not_found and
// Route.handle; recorded as fastapi.no_route and fastapi.method_not_allowed).
func TestNoRouteAndWrongMethodMatchStarlette(t *testing.T) {
	t.Parallel()
	v := loadVectors(t)
	b := newBench(t, unitOf(route("POST", "/v1/things/{id}", userPolicy(), echo)))

	missing := b.do(t, request{method: "GET", path: "/v1/nothing/here"})
	python := v.FastAPI["no_route"]
	if missing.Code != python.Status || !sameBody(t, missing.Body.Bytes(), python.Body) {
		t.Fatalf("got %d %s", missing.Code, missing.Body)
	}
	if n := b.requests(t, "none", "unmatched", "GET", "4xx", apix.ReasonNoRoute); n != 1 {
		t.Fatalf("no_route counted %v times", n)
	}

	wrong := b.do(t, request{method: "PUT", path: "/v1/things/7"})
	python = v.FastAPI["method_not_allowed"]
	if wrong.Code != python.Status || !sameBody(t, wrong.Body.Bytes(), python.Body) || wrong.Header().Get("Allow") != python.Allow {
		t.Fatalf("got %d %s Allow=%q; Python %d Allow=%q", wrong.Code, wrong.Body, wrong.Header().Get("Allow"), python.Status, python.Allow)
	}
	if n := b.requests(t, "none", "unmatched", "PUT", "4xx", apix.ReasonMethodNotAllowed); n != 1 {
		t.Fatalf("method_not_allowed counted %v times", n)
	}
	// A method no route may declare is one bounded label.
	b.do(t, request{method: "PROPFIND", path: "/v1/things/7"})
	if n := b.requests(t, "none", "unmatched", "other", "4xx", apix.ReasonMethodNotAllowed); n != 1 {
		t.Fatalf("an unknown method was not counted under the bounded label (%v)", n)
	}
}

// A7. Starlette answers 405 to HEAD on a GET route declared with methods=["GET"] only when
// the route was added without HEAD; FastAPI's decorators add none (recorded as
// fastapi.head_on_get_route). Go's mux would serve the GET handler.
func TestA7HeadOnAGetRouteIs405(t *testing.T) {
	t.Parallel()
	v := loadVectors(t)
	ran := false
	handler := func(context.Context, apix.Call, apix.Input) (apix.Output, error) {
		ran = true
		return apix.Output{}, nil
	}
	b := newBench(t, unitOf(route("GET", "/v1/things/{id}", userPolicy(), handler)))
	got := b.do(t, request{method: "HEAD", path: "/v1/things/7", uid: testUID})
	if got.Code != v.FastAPI["head_on_get_route"].Status || got.Header().Get("Allow") != "GET" {
		t.Fatalf("got %d Allow=%q", got.Code, got.Header().Get("Allow"))
	}
	if ran || got.Body.Len() != 0 {
		t.Fatal("the GET handler served a HEAD request")
	}
}

// A8. For a path two routes serve under different methods, Starlette's Allow names only
// the first route's method (recorded as fastapi.method_not_allowed: POST and GET exist,
// Allow is "POST"). Go names every method the path accepts, as RFC 9110 15.5.6 asks.
func TestA8AllowListsEveryMethodThePathAccepts(t *testing.T) {
	t.Parallel()
	v := loadVectors(t)
	b := newBench(t, unitOf(
		route("POST", "/v1/things/{id}", userPolicy(), echo),
		route("GET", "/v1/things/{id}", userPolicy(), echo),
	))
	got := b.do(t, request{method: "PUT", path: "/v1/things/7"})
	if got.Code != http.StatusMethodNotAllowed || got.Header().Get("Allow") != "GET, POST" {
		t.Fatalf("got %d Allow=%q", got.Code, got.Header().Get("Allow"))
	}
	if python := v.FastAPI["method_not_allowed"].Allow; python != "POST" {
		t.Fatalf("Python's Allow is now %q: revisit A8", python)
	}
}

// A handler sees only the headers its Policy lists.
func TestHandlerSeesOnlyTheHeadersItsPolicyLists(t *testing.T) {
	t.Parallel()
	policy := userPolicy()
	policy.Headers = []string{"X-App-Platform"}
	var platform, authorization, other string
	handler := func(_ context.Context, _ apix.Call, in apix.Input) (apix.Output, error) {
		platform, authorization, other = in.Header("x-app-platform"), in.Header("Authorization"), in.Header("X-Other")
		return apix.Output{Body: in.Query("tag")}, nil
	}
	b := newBench(t, unitOf(route("GET", "/v1/things/{id}", policy, handler)))
	got := b.do(t, request{
		method: "GET", path: "/v1/things/7?tag=a&tag=b", uid: testUID,
		headers: map[string]string{"X-App-Platform": "ios", "X-Other": "x"},
	})
	if platform != "ios" || authorization != "" || other != "" {
		t.Fatalf("platform=%q authorization=%q other=%q", platform, authorization, other)
	}
	if got.Body.String() != `["a","b"]` {
		t.Fatalf("query values = %s", got.Body)
	}
}

// Call.Operation through the shell: stable for one Idempotency-Key, unique without one.
func TestOperationFollowsTheIdempotencyKey(t *testing.T) {
	t.Parallel()
	handler := func(_ context.Context, call apix.Call, _ apix.Input) (apix.Output, error) {
		return apix.Output{Body: call.Operation("charge")}, nil
	}
	b := newBench(t, unitOf(route("POST", "/v1/things/{id}", userPolicy(), handler)))
	keyed := request{method: "POST", path: "/v1/things/7", uid: testUID, headers: map[string]string{"Idempotency-Key": "key-1"}}
	first, second := b.do(t, keyed).Body.String(), b.do(t, keyed).Body.String()
	if first != second || len(first) != 34 {
		t.Fatalf("one key gave %s and %s", first, second)
	}
	keyed.uid = "uid-test-2"
	if other := b.do(t, keyed).Body.String(); other == first {
		t.Fatal("two tenants share an operation for one key")
	}
	plain := request{method: "POST", path: "/v1/things/7", uid: testUID}
	if a, c := b.do(t, plain).Body.String(), b.do(t, plain).Body.String(); a == c {
		t.Fatal("two requests without a key share an operation")
	}
}

func TestQueryNamesShareDecodedValues(t *testing.T) {
	handler := func(_ context.Context, _ apix.Call, in apix.Input) (apix.Output, error) {
		return apix.Output{Body: [][]string{in.QueryNames(), in.Query("tag"), in.Query("empty")}}, nil
	}
	b := newBench(t, unitOf(route("GET", "/v1/things/{id}", userPolicy(), handler)))
	got := b.do(t, request{method: "GET", path: "/v1/things/7?tag=a&empty&%74ag=b&blank=", uid: testUID})
	if got.Body.String() != `[["blank","empty","tag"],["a","b"],[""]]` {
		t.Fatal(got.Body)
	}
}
