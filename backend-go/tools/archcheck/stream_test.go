package main

import (
	"strings"
	"testing"
)

func TestAStreamFamilyIsClassifiedByItsPath(t *testing.T) {
	t.Parallel()
	for dir, want := range map[string]role{
		"internal/stream/listen":       roleStream,
		"internal/stream/listen/lep":   roleStream,
		"internal/stream/listen/rules": roleRules,
		"internal/stream":              roleNone,
		"internal/streaming":           roleFamily,
	} {
		if got := roleOf(dir); got != want {
			t.Errorf("roleOf(%q) = %s, want %s", dir, got, want)
		}
	}
	files := clean()
	files["internal/stream/stray.go"] = "package stream\n"
	expect(t, problems(t, files), "internal/stream", "package has no role")
}

func TestAStreamFamilyImportsOnlyItsSubtreeClockAndCrypt(t *testing.T) {
	t.Parallel()
	files := clean()
	files["internal/stream/relay/leak.go"] = "package relay\n\nimport (\n\t\"net/http\"\n\n\t_ \"github.com/jackc/pgx/v5\"\n" +
		"\t_ \"" + module + "/internal/billing\"\n\t_ \"" + module + "/internal/platform/pg\"\n\t_ \"" + module +
		"/internal/queue\"\n\t_ \"" + module + "/internal/stream/other\"\n\t_ \"" + module +
		"/internal/adapters/socket\"\n)\n\nvar _ = http.MethodGet\n"
	files["internal/billing/stream.go"] = "package billing\n\nimport _ \"" + module + "/internal/stream/relay\"\n"
	files["internal/stream/relay/rules/impure.go"] = "package rules\n\nimport (\n\t\"os\"\n\n\t_ \"" + module +
		"/internal/stream/relay\"\n)\n\nvar _ = os.Args\n"
	found := problems(t, files)
	const leak = "internal/stream/relay/leak.go"
	expect(t, found, leak, "a stream package", `"net/http"`, "does no I/O")
	expect(t, found, leak, "github.com/jackc/pgx/v5", "never a client library")
	expect(t, found, leak, "internal/billing", "a job family and a stream family do not import each other")
	expect(t, found, leak, "internal/platform/pg", "only clock and crypt")
	expect(t, found, leak, "internal/queue", "holds no queue job")
	expect(t, found, leak, "internal/stream/other", "stream families do not import each other")
	expect(t, found, leak, "internal/adapters/socket", "binary passes the adapter in")
	expect(t, found, "internal/billing/stream.go", "a job family and a stream family do not import each other")
	expect(t, found, "internal/stream/relay/rules/impure.go", `"os"`, "a rules package decides")
	expect(t, found, "internal/stream/relay/rules/impure.go", "internal/stream/relay", "imports nothing from the module")
	for _, problem := range found {
		if strings.HasPrefix(problem, "internal/stream/relay/session.go") || strings.HasPrefix(problem, "internal/adapters/socket/") {
			t.Errorf("an import the rules allow was reported: %s", problem)
		}
	}
}

func TestAStreamPortThatCanLeaveTheProcessMustTakeItsSessionToken(t *testing.T) {
	t.Parallel()
	files := clean()
	files["internal/stream/relay/unguarded.go"] = `package relay

import "context"

type Store interface {
	Put(ctx context.Context, key string) error
	Name() string
}

type Fetch func(ctx context.Context, key string) error

type Hooks struct {
	Each func(context.Context, func(Session string)) error
}
`
	files["internal/stream/relay/wire/own.go"] = `package wire

import "context"

type Session struct{}

type Mirror interface {
	Copy(ctx context.Context, s Session) error
}
`
	found := problems(t, files)
	expect(t, found, "unguarded.go:6", "port method Store.Put", "no Session from its stream family")
	expect(t, found, "unguarded.go:10", "function type Fetch", "no Session")
	expect(t, found, "unguarded.go:13", "function-typed field or parameter", "no Session")
	expect(t, found, "wire/own.go:8", "port method Mirror.Copy", "no Session")
	for _, problem := range found {
		if strings.Contains(problem, "Store.Name") || strings.Contains(problem, "Upstream.") || strings.Contains(problem, "Sink.") {
			t.Errorf("a port that follows the rule was reported: %s", problem)
		}
		if strings.Contains(problem, "queue.Guarded") {
			t.Errorf("a stream port was held to the queue rule: %s", problem)
		}
	}
}

func TestASessionTokenIsMadeAndStoredOnlyByItsFamilyRoot(t *testing.T) {
	t.Parallel()
	files := clean()
	files["internal/adapters/socket/forge.go"] = `package socket

import r "` + module + `/internal/stream/relay"

type holder struct {
	kept r.Session
	late *r.Session
}

func forge() r.Session { return r.Session{} }
`
	files["internal/stream/relay/wire/keep.go"] = `package wire

import "` + module + `/internal/stream/relay"

type cache struct{ last relay.Session }
`
	files["cmd/svc/dot.go"] = "package main\n\nimport . \"" + module + "/internal/stream/relay\"\n\nvar _ Upstream\n"
	found := problems(t, files)
	expect(t, found, "forge.go:6", "r.Session must not be stored in a struct")
	expect(t, found, "forge.go:7", "r.Session must not be stored in a struct")
	expect(t, found, "forge.go:10", "r.Session is made only by its stream family")
	expect(t, found, "wire/keep.go:5", "relay.Session must not be stored")
	expect(t, found, "cmd/svc/dot.go", "import a stream family under its own name")
	for _, problem := range found {
		if strings.HasPrefix(problem, "internal/stream/relay/session.go") {
			t.Errorf("the family root storing its own token was reported: %s", problem)
		}
	}
}

func TestAStreamFamilyRootNeedsAReadmeAndEveryPackageNeedsTests(t *testing.T) {
	t.Parallel()
	files := clean()
	delete(files, "internal/stream/relay/README.md")
	delete(files, "internal/stream/relay/wire/wire_test.go")
	found := problems(t, files)
	expect(t, found, "internal/stream/relay: no README.md")
	expect(t, found, "internal/stream/relay/wire: no test function")
	for _, problem := range found {
		if strings.Contains(problem, "internal/stream/relay/wire: no README.md") {
			t.Errorf("a stream subpackage was asked for a README: %s", problem)
		}
	}
}

func TestASessionTokenCannotBeMadeFromAZeroValueNewOrAConversion(t *testing.T) {
	t.Parallel()
	files := clean()
	files["internal/adapters/socket/zero.go"] = `package socket

import (
	"context"

	r "` + module + `/internal/stream/relay"
)

type alias = r.Session

type named r.Session

var global r.Session

func zero(ctx context.Context, d Dialer) error {
	var fake r.Session
	p := new(r.Session)
	c := r.Session(fake)
	var many [2]r.Session
	var none *r.Session
	var list []r.Session
	_, _, _, _ = c, many, none, list
	return d.Dial(ctx, p, "")
}

func pass(s *r.Session) *r.Session { return s }
`
	found := problems(t, files)
	for _, line := range []string{"zero.go:9", "zero.go:11", "zero.go:13", "zero.go:16", "zero.go:17", "zero.go:18", "zero.go:19"} {
		expect(t, found, line, "r.Session is made only by its stream family")
	}
	for _, problem := range found {
		for _, line := range []string{"zero.go:20:", "zero.go:21:", "zero.go:23:", "zero.go:24:", "zero.go:26:"} {
			if strings.HasPrefix(problem, "internal/adapters/socket/"+line) {
				t.Errorf("a pointer, slice, parameter or result was reported: %s", problem)
			}
		}
	}
}
