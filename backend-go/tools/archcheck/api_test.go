package main

import (
	"fmt"
	"strings"
	"testing"
)

const apixStub = `package apix

// Call is the capability of one authenticated request.
type Call interface {
	Err() error
	Tenant() string
}

// Reason is a closed, per-unit reason for a response.
type Reason string
`

const designFixture = "DESIGN: ledgers.\n\n## Reads\n\nNone.\n\n## Implicit state\n\nNone.\n\n## 9. Crash and race table\n\n| Step |\n"

// cleanAPI is an HTTP unit the checker has never heard of: a root package with a port, a
// subpackage, a rules package, and an adapter that implements the port.
func cleanAPI() map[string]string {
	return map[string]string{
		"internal/platform/apix/apix.go":      apixStub,
		"internal/platform/apix/apix_test.go": testFile("apix", "Apix"),
		"internal/api/ledgers/ports.go": `package ledgers

import (
	"context"

	"` + module + `/internal/api/ledgers/wire"
	"` + module + `/internal/platform/apix"
	"` + module + `/internal/platform/clock"
)

var _ = clock.Now

type Store interface {
	Load(ctx context.Context, call apix.Call, id string) (wire.Entry, error)
	Label() string
}
`,
		"internal/api/ledgers/reasons.go": `package ledgers

import "` + module + `/internal/platform/apix"

const (
	ReasonMissing apix.Reason = "missing"
	reasonStale   apix.Reason = "stale"
)

func Reasons() []apix.Reason { return []apix.Reason{ReasonMissing, reasonStale} }
`,
		"internal/api/ledgers/ledgers_test.go":     testFile("ledgers", "Ledgers"),
		"internal/api/ledgers/README.md":           "# ledgers\n\n`TestLedgers`\n",
		"docs/ports/ledgers/DESIGN.md":             designFixture,
		"internal/api/ledgers/wire/wire.go":        "package wire\n\n// Entry is one row.\ntype Entry struct{ ID string }\n",
		"internal/api/ledgers/wire/wire_test.go":   testFile("wire", "LedgerWire"),
		"internal/api/ledgers/rules/rules.go":      "package rules\n\nimport \"time\"\n\nfunc Open(t time.Time) time.Time { return t }\n",
		"internal/api/ledgers/rules/rules_test.go": testFile("rules", "LedgerRules"),
		"internal/adapters/ledgerstore/store.go": `package ledgerstore

import (
	"context"

	"` + module + `/internal/api/ledgers"
	"` + module + `/internal/api/ledgers/wire"
	"` + module + `/internal/platform/apix"
)

type Store struct{ name string }

func (s Store) Load(ctx context.Context, call apix.Call, id string) (wire.Entry, error) {
	return wire.Entry{ID: id + call.Tenant()}, ctx.Err()
}

func (s Store) Label() string { return s.name }

var _ ledgers.Store = Store{}
`,
		"internal/adapters/ledgerstore/store_test.go": testFile("ledgerstore", "LedgerStore"),
		"internal/adapters/ledgerstore/README.md":     "# ledgerstore\n\n`TestLedgerStore`\n",
	}
}

func TestAnAPIUnitIsClassifiedByItsPath(t *testing.T) {
	t.Parallel()
	for dir, want := range map[string]role{
		"internal/api/ledgers":       roleAPI,
		"internal/api/ledgers/wire":  roleAPI,
		"internal/api/ledgers/rules": roleRules,
		"internal/api":               roleNone,
		"internal/apis":              roleFamily,
	} {
		if got := roleOf(dir); got != want {
			t.Errorf("roleOf(%q) = %s, want %s", dir, got, want)
		}
	}
	files := clean()
	files["internal/api/stray.go"] = "package api\n"
	expect(t, problems(t, files), "internal/api", "package has no role")
}

func TestAnAPIUnitImportsOnlyItsSubtreeTheShellClockAndCrypt(t *testing.T) {
	t.Parallel()
	files := clean()
	// None of these unit names appears anywhere in the checker.
	files["internal/api/ledgers/leak.go"] = "package ledgers\n\nimport (\n\t\"net/http\"\n\t\"os\"\n\n" +
		"\t_ \"github.com/jackc/pgx/v5\"\n" +
		"\t_ \"" + module + "/internal/adapters/ledgerstore\"\n" +
		"\t_ \"" + module + "/internal/api/invoices\"\n" +
		"\t_ \"" + module + "/internal/billing\"\n" +
		"\t_ \"" + module + "/internal/platform/apix/apitest\"\n" +
		"\t_ \"" + module + "/internal/platform/pg\"\n" +
		"\t_ \"" + module + "/internal/queue\"\n" +
		"\t_ \"" + module + "/internal/stream/relay\"\n" +
		")\n\nvar _ = http.MethodGet\nvar _ = os.Args\n"
	files["internal/api/invoices/invoices.go"] = "package invoices\n"
	files["internal/api/invoices/invoices_test.go"] = testFile("invoices", "Invoices")
	files["internal/api/invoices/README.md"] = "# invoices\n"
	files["internal/billing/unit.go"] = "package billing\n\nimport _ \"" + module + "/internal/api/ledgers\"\n"
	files["internal/stream/relay/unit.go"] = "package relay\n\nimport _ \"" + module + "/internal/api/ledgers\"\n"
	files["internal/platform/clock/unit.go"] = "package clock\n\nimport _ \"" + module + "/internal/api/ledgers\"\n"
	files["internal/queue/unit.go"] = "package queue\n\nimport _ \"" + module + "/internal/api/ledgers\"\n"
	files["internal/api/ledgers/rules/impure.go"] = "package rules\n\nimport _ \"" + module + "/internal/api/ledgers\"\n"
	found := problems(t, files)
	const leak = "internal/api/ledgers/leak.go"
	expect(t, found, leak, "a unit package", `"net/http"`, "never sees net/http")
	expect(t, found, leak, `"os"`, "does no I/O itself")
	expect(t, found, leak, "github.com/jackc/pgx/v5", "never a client library")
	expect(t, found, leak, "internal/adapters/ledgerstore", "binary passes the adapter in")
	expect(t, found, leak, "internal/api/invoices", "API units do not import each other")
	expect(t, found, leak, "internal/billing", "an API unit and a job or stream family do not import each other")
	expect(t, found, leak, "internal/platform/apix/apitest", "only apix, clock and crypt")
	expect(t, found, leak, "internal/platform/pg", "only apix, clock and crypt")
	expect(t, found, leak, "internal/queue", "holds no queue job")
	expect(t, found, leak, "internal/stream/relay", "an API unit and a job or stream family do not import each other")
	expect(t, found, "internal/billing/unit.go", "an API unit and a job or stream family do not import each other")
	expect(t, found, "internal/stream/relay/unit.go", "an API unit and a job or stream family do not import each other")
	expect(t, found, "internal/platform/clock/unit.go", "platform packages are shared helpers")
	expect(t, found, "internal/queue/unit.go", "the queue knows no job kind")
	expect(t, found, "internal/api/ledgers/rules/impure.go", "imports nothing from the module")
	for _, problem := range found {
		if strings.HasPrefix(problem, "internal/api/ledgers/ports.go") || strings.HasPrefix(problem, "internal/adapters/ledgerstore/") {
			t.Errorf("an import the rules allow was reported: %s", problem)
		}
	}
}

func TestAnAPIUnitShipsAReadmeAndTestsLikeAFamily(t *testing.T) {
	t.Parallel()
	files := clean()
	delete(files, "internal/api/ledgers/README.md")
	delete(files, "internal/api/ledgers/wire/wire_test.go")
	found := problems(t, files)
	expect(t, found, "internal/api/ledgers: no README.md")
	expect(t, found, "internal/api/ledgers/wire: no test function")
}

func TestAnAPIUnitTestMayUseTheShellTestKit(t *testing.T) {
	t.Parallel()
	files := clean()
	files["internal/platform/apix/apitest/apitest.go"] = "package apitest\n"
	files["internal/api/ledgers/kit_test.go"] = "package ledgers_test\n\nimport (\n\t\"net/http/httptest\"\n\n\t_ \"" + module +
		"/internal/platform/apix/apitest\"\n)\n\nvar _ = httptest.NewRecorder\n"
	if found := problems(t, files); len(found) != 0 {
		t.Fatalf("a unit test using the shell's test kit was reported:\n%s", strings.Join(found, "\n"))
	}
}

func TestAnAdapterMayImportAnAPIUnitButNotAnotherAdapter(t *testing.T) {
	t.Parallel()
	files := clean()
	// An adapter implements a unit's ports, so it imports the unit and the shell. It still may
	// not reach another adapter, and a binary is where the two meet.
	files["internal/adapters/ledgerstore/peer.go"] = "package ledgerstore\n\nimport _ \"" + module + "/internal/adapters/stripe\"\n"
	files["cmd/served/main.go"] = "package main\n\nimport (\n\t_ \"" + module + "/internal/adapters/ledgerstore\"\n\t_ \"" + module +
		"/internal/api/ledgers\"\n\t_ \"" + module + "/internal/platform/apix\"\n)\n\nfunc main() {}\n"
	found := problems(t, files)
	expect(t, found, "internal/adapters/ledgerstore/peer.go", "adapters do not depend on each other")
	for _, problem := range found {
		if strings.HasPrefix(problem, "internal/adapters/ledgerstore/store.go") || strings.HasPrefix(problem, "cmd/served/") {
			t.Errorf("an adapter or binary importing an API unit was reported: %s", problem)
		}
	}
	if len(found) != 1 {
		t.Errorf("unexpected problems:\n%s", strings.Join(found, "\n"))
	}
}

func TestAnAPIPortThatCanLeaveTheProcessMustTakeTheRequestsCall(t *testing.T) {
	t.Parallel()
	files := clean()
	files["internal/api/ledgers/unguarded.go"] = `package ledgers

import (
	"context"

	"` + module + `/internal/platform/apix"
)

type Mailer interface {
	Send(ctx context.Context, to string) error
	Each(ctx context.Context, fn func(apix.Call) error) error
	Name() string
}

type Fetch func(ctx context.Context, key string) error

type Hooks struct {
	After func(context.Context, string) error
	Named func(ctx context.Context, call apix.Call) error
}
`
	files["internal/api/ledgers/wire/own.go"] = `package wire

import "context"

type Call interface{ Tenant() string }

type Mirror interface {
	Copy(ctx context.Context, call Call) error
}
`
	files["internal/api/ledgers/wire/renamed.go"] = `package wire

import (
	"context"

	shell "` + module + `/internal/platform/apix"
)

type Sink interface {
	Put(ctx context.Context, call shell.Call, row Entry) error
	Drop(ctx context.Context, call *shell.Call) error
}
`
	found := problems(t, files)
	expect(t, found, "unguarded.go", "Mailer.Send", "no apix.Call")
	expect(t, found, "unguarded.go", "Mailer.Each", "no apix.Call")
	expect(t, found, "unguarded.go", "function type Fetch", "no apix.Call")
	expect(t, found, "unguarded.go:18", "function-typed field or parameter", "no apix.Call")
	expect(t, found, "wire/own.go", "Mirror.Copy", "no apix.Call")
	expect(t, found, "wire/renamed.go", "Sink.Drop", "no apix.Call")
	for _, problem := range found {
		for _, fine := range []string{"Mailer.Name", "Store.", "unguarded.go:19", "Sink.Put"} {
			if strings.Contains(problem, fine) {
				t.Errorf("a port that follows the rule was reported: %s", problem)
			}
		}
	}
	if len(found) != 6 {
		t.Errorf("unexpected problems:\n%s", strings.Join(found, "\n"))
	}
}

func TestACallCannotBeStoredOrMintedOutsideTheShellAndItsTests(t *testing.T) {
	t.Parallel()
	files := clean()
	files["internal/platform/apix/apitest/apitest.go"] = "package apitest\n\nimport \"" + module +
		"/internal/platform/apix\"\n\ntype kept struct{ call apix.Call }\n\nvar _ = kept{}\n"
	files["internal/platform/apix/server.go"] = "package apix\n\ntype request struct{ call Call }\n\nvar _ = request{}\n"
	files["internal/adapters/ledgerstore/keep.go"] = `package ledgerstore

import (
	shell "` + module + `/internal/platform/apix"
	_ "` + module + `/internal/platform/apix/apitest"
)

type session struct {
	owner shell.Call
	queue []shell.Call
	byID  map[string]*shell.Call
	run   func(shell.Call) error
	port  interface{ Do(shell.Call) }
}

var _ = shell.CallForTest
`
	files["internal/api/ledgers/keep.go"] = "package ledgers\n\nimport . \"" + module + "/internal/platform/apix\"\n\nvar _ Reason\n"
	files["cmd/kitd/main.go"] = "package main\n\nimport _ \"" + module + "/internal/platform/apix/apitest\"\n\nfunc main() {}\n"
	files["internal/adapters/ledgerstore/keep_test.go"] = "package ledgerstore\n\nimport (\n\t\"" + module + "/internal/platform/apix\"\n\t_ \"" +
		module + "/internal/platform/apix/apitest\"\n)\n\ntype row struct{ call apix.Call }\n\nvar _ = row{}\n"
	found := problems(t, files)
	const keep = "internal/adapters/ledgerstore/keep.go"
	expect(t, found, keep+":5", "apitest mints an apix.Call for tests")
	expect(t, found, keep+":9", "must not be stored in a struct")
	expect(t, found, keep+":10", "must not be stored in a struct")
	expect(t, found, keep+":11", "must not be stored in a struct")
	expect(t, found, keep+":16", "CallForTest is for tests")
	expect(t, found, "internal/api/ledgers/keep.go", "import apix under its own name")
	if len(found) != 6 {
		t.Errorf("the shell, its test kit, a kit binary, a test, or a function-typed field was reported:\n%s", strings.Join(found, "\n"))
	}
}

func TestACallStaysInsideItsRequest(t *testing.T) {
	t.Parallel()
	const fixture = `import "` + module + `/internal/platform/apix"
func use(apix.Call) {}
func escape(call apix.Call, ch chan func(), submit func(func())) func() {
	go use(call) // reject
	go call.Err() // reject
	go func(){ use(call) }() // reject
	stored := func(){ use(call) } // reject
	ch <- func(){ use(call) } // reject
	submit(func(){ use(call) }) // reject
	(func(){ use(call) })()
	defer func(){ use(call) }()
	tenant := call.Tenant()
	go func(){ _ = tenant }()
	check := call.Err // reject
	_ = check
	stored()
	go func(any){}(any(call)) // reject
	go func(error){}(call.Err())
	inner := func(call apix.Call){ use(call) }
	inner(call)
	return func(){ use(call) } // reject
}
`
	root := write(t, map[string]string{
		"internal/queue/queue.go":            queueStub,
		"internal/platform/apix/apix.go":     apixStub,
		"internal/api/ledgers/calls.go":      "package ledgers\n" + fixture,
		"internal/adapters/ledgerstore/c.go": "package ledgerstore\n" + fixture,
		"cmd/served/calls.go":                "package main\n" + fixture + "func main() {}\n",
		// The shell itself is where a Call is made and held for the length of a request.
		"internal/platform/apix/serve.go": "package apix\nfunc serve(call Call, run func(func())) { run(func(){ _ = call.Err() }) }\n",
	})
	found, err := checkTypes(t.Context(), root, module)
	if err != nil {
		t.Fatal(err)
	}
	want := 0
	for _, file := range []string{"internal/api/ledgers/calls.go", "internal/adapters/ledgerstore/c.go", "cmd/served/calls.go"} {
		for i, line := range strings.Split(fixture, "\n") {
			if strings.Contains(line, "// reject") {
				want++
				expect(t, found, fmt.Sprintf("%s:%d:", file[strings.LastIndex(file, "/")+1:], i+2), "outlive")
			}
		}
	}
	if len(found) != want {
		t.Fatalf("got %d diagnostics, want %d:\n%s", len(found), want, strings.Join(found, "\n"))
	}
}

func TestReasonsListsEveryReasonConstantOfAnAPIPackageOnce(t *testing.T) {
	t.Parallel()
	const head = "\n\nimport \"" + module + "/internal/platform/apix\"\n\n"
	root := write(t, map[string]string{
		"internal/queue/queue.go":        queueStub,
		"internal/platform/apix/apix.go": apixStub,
		// Complete, with a constant in another file, an unexported one and unrelated constants.
		"internal/api/credits/reasons.go": "package credits" + head +
			"const ReasonMissing apix.Reason = \"missing\"\nconst Label = \"credits\"\nconst limit int = 3\n" +
			"func Reasons() []apix.Reason { return []apix.Reason{ReasonMissing, reasonStale} }\n",
		"internal/api/credits/more.go": "package credits" + head + "const reasonStale apix.Reason = \"stale\"\n",
		// A package with no reasons needs no lister.
		"internal/api/credits/wire/wire.go": "package wire\n\nconst Version = 1\n",
		"internal/api/ledgers/reasons.go": "package ledgers" + head +
			"const ReasonMissing apix.Reason = \"missing\"\nconst reasonStale apix.Reason = \"stale\"\n" +
			"func Reasons() []apix.Reason { return []apix.Reason{ReasonMissing} }\n",
		"internal/api/payouts/reasons.go": "package payouts" + head +
			"const ReasonMissing apix.Reason = \"missing\"\n" +
			"func Reasons() []apix.Reason { return []apix.Reason{ReasonMissing, ReasonMissing, \"typed_here\"} }\n",
		"internal/api/invoices/reasons.go": "package invoices" + head + "const ReasonMissing apix.Reason = \"missing\"\n",
		"internal/api/refunds/reasons.go": "package refunds" + head +
			"const ReasonMissing apix.Reason = \"missing\"\nfunc Reasons() []string { return []string{string(ReasonMissing)} }\n",
		"internal/api/refunds/wire/reasons.go": "package wire" + head +
			"const ReasonMissing apix.Reason = \"missing\"\n" +
			"func Reasons() []apix.Reason { all := []apix.Reason{ReasonMissing}; return all }\n",
		// A job family may name a function Reasons; the rule is the API role's.
		"internal/billing/reasons.go": "package billing\n\nfunc Reasons() []string { return nil }\n",
	})
	found, err := checkTypes(t.Context(), root, module)
	if err != nil {
		t.Fatal(err)
	}
	expect(t, found, "internal/api/ledgers/reasons.go", "got [ReasonMissing], want [ReasonMissing reasonStale]")
	expect(t, found, "internal/api/payouts/reasons.go", "got [<expression> ReasonMissing ReasonMissing], want [ReasonMissing]")
	expect(t, found, "internal/api/invoices", "declares apix.Reason constants [ReasonMissing] but no func Reasons()")
	expect(t, found, "internal/api/refunds/reasons.go", "Reasons must be func Reasons() []apix.Reason")
	expect(t, found, "internal/api/refunds/wire/reasons.go", "got [], want [ReasonMissing]")
	if len(found) != 5 {
		t.Fatalf("unexpected diagnostics:\n%s", strings.Join(found, "\n"))
	}
}

func TestAnAPIUnitShipsItsDesignNoteWithImplicitStateAndACrashTable(t *testing.T) {
	t.Parallel()
	files := clean()
	// A unit with only a rules package so far still needs its note.
	files["internal/api/invoices/rules/rules.go"] = "package rules\n"
	files["internal/api/invoices/rules/rules_test.go"] = testFile("rules", "InvoiceRules")
	// A hyphenated unit name describes a Go directory without the hyphen.
	files["internal/api/latefees/latefees.go"] = "package latefees\n"
	files["internal/api/latefees/latefees_test.go"] = testFile("latefees", "LateFees")
	files["internal/api/latefees/README.md"] = "# late fees\n"
	files["docs/ports/late-fees/DESIGN.md"] = designFixture
	// Prose and bold text are not headings, and one heading is not both.
	files["internal/api/payouts/payouts.go"] = "package payouts\n"
	files["internal/api/payouts/payouts_test.go"] = testFile("payouts", "Payouts")
	files["internal/api/payouts/README.md"] = "# payouts\n"
	files["docs/ports/payouts/DESIGN.md"] = "DESIGN: payouts.\n\n**Implicit state** none.\n\nThe crash and race table is below.\n\n### crash and race table\n"
	// A note for a unit with no code, and other documents, ask for nothing.
	files["docs/ports/refunds/DESIGN.md"] = "DESIGN: refunds.\n"
	files["docs/ports/README.md"] = "# ports\n"
	found := problems(t, files)
	expect(t, found, "internal/api/invoices: no docs/ports/invoices/DESIGN.md")
	expect(t, found, "docs/ports/payouts/DESIGN.md", `no heading "Implicit state"`)
	if len(found) != 2 {
		t.Fatalf("unexpected problems:\n%s", strings.Join(found, "\n"))
	}
}

func TestAPlatformPackageMayImportItsOwnRulesAndNoOthers(t *testing.T) {
	t.Parallel()
	files := clean()
	// The HTTP shell keeps its pure parts (policy validation, error mapping) in apix/rules.
	files["internal/platform/apix/rules/rules.go"] = "package rules\n\nfunc Valid(name string) bool { return name != \"\" }\n"
	files["internal/platform/apix/rules/rules_test.go"] = testFile("rules", "ShellRules")
	files["internal/platform/apix/policy.go"] = "package apix\n\nimport \"" + module + "/internal/platform/apix/rules\"\n\nvar _ = rules.Valid\n"
	if found := problems(t, files); len(found) != 0 {
		t.Fatalf("a platform package importing its own rules was reported:\n%s", strings.Join(found, "\n"))
	}
	files["internal/platform/clock/borrow.go"] = "package clock\n\nimport (\n\t_ \"" + module + "/internal/billing/rules\"\n\t_ \"" + module +
		"/internal/platform/apix/rules\"\n)\n"
	files["internal/platform/apix/kit/kit.go"] = "package kit\n\nimport _ \"" + module + "/internal/platform/apix/rules\"\n"
	files["internal/platform/apix/kit/kit_test.go"] = testFile("kit", "Kit")
	found := problems(t, files)
	expect(t, found, "internal/platform/clock/borrow.go", "internal/billing/rules", "platform packages are shared helpers")
	expect(t, found, "internal/platform/clock/borrow.go", "internal/platform/apix/rules", "platform packages are shared helpers")
	expect(t, found, "internal/platform/apix/kit/kit.go", "internal/platform/apix/rules", "platform packages are shared helpers")
	if len(found) != 3 {
		t.Fatalf("unexpected problems:\n%s", strings.Join(found, "\n"))
	}
}
