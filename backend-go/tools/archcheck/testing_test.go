package main

import "testing"

func TestCommandTestingUsesProductionDependencyGraph(t *testing.T) {
	t.Parallel()
	root := write(t, map[string]string{
		"cmd/listend/main.go":       "package main\nfunc main() {}",
		"cmd/listend/main_test.go":  "package main\nimport _ \"testing\"",
		"cmd/apid/main.go":          "package main\nimport _ \"" + module + "/internal/helper\"\nfunc main() {}",
		"internal/helper/helper.go": "package helper\nimport _ \"testing\"",
		"cmd/new/main.go":           "package main\nimport _ \"testing\"\nfunc main() {}",
	})
	found, err := checkTypes(t.Context(), root, module)
	if err != nil {
		t.Fatal(err)
	}
	expect(t, found, "cmd/apid", "depends on testing")
	expect(t, found, "cmd/new", "depends on testing")
	if len(found) != 2 {
		t.Fatalf("unexpected problems: %v", found)
	}
}

func TestCommandTestingRejectsFormerExceptions(t *testing.T) {
	t.Parallel()
	for _, dir := range []string{"cmd/batchreplayd", "cmd/batchshadowd", "cmd/jobd", "cmd/workerd"} {
		pkg := buildPackage{Name: "main", Deps: []string{"testing"}}
		expect(t, commandTesting(dir, pkg), "depends on testing")
		pkg.Deps = nil
		if found := commandTesting(dir, pkg); len(found) > 0 {
			t.Fatal(found)
		}
	}
}

func TestFixtureOrder(t *testing.T) {
	t.Parallel()
	root := write(t, map[string]string{"fixtures_test.go": `package fixtures
import (
 r "` + module + `/internal/platform/redisx/redistest"
 "` + module + `/internal/platform/docstore/docstoretest"
)
func TestRedis(t *testing.T) {
 t.Cleanup(func(){ t.Error("assertion") })
 probe(r.Open(t, getenv))
}
func TestDocs(t *testing.T) {
 t.Run("case",func(sub *testing.T) {
  sub.Cleanup(check)
  db := docstoretest.Open(sub)
 })
}
func TestSafe(t *testing.T) {
 t.Cleanup(pool.Close)
 if cond { t.Cleanup(check) }
 db := docstoretest.Open(t)
 t.Cleanup(check)
 other.Open(t)
 r.Open(otherTest, getenv)
 t.Run("case",func(t *testing.T) { r.Open(t, getenv) })
}
`})
	tree, err := load(root)
	if err != nil {
		t.Fatal(err)
	}
	found := checkFixtureOrder(tree)
	expect(t, found, "r.Open", "skip")
	expect(t, found, "docstoretest.Open", "skip")
	if len(found) != 2 {
		t.Fatalf("unexpected problems: %v", found)
	}
}

func TestDesktopRejectsEveryLateRedisOpen(t *testing.T) {
	t.Parallel()
	const path = "internal/adapters/desktopstore/emulator_test.go"
	for count, want := range []int{0, 1, 2} {
		body := `package desktopstore_test
import r "` + module + `/internal/platform/redisx/redistest"
func TestPublicRoutesWithRedisAndFirestoreFences(t *testing.T) {
 t.Cleanup(check)
`
		for range count {
			body += "r.Open(t, getenv)\n"
		}
		tree, err := load(write(t, map[string]string{path: body + "}"}))
		if err != nil {
			t.Fatal(err)
		}
		if found := checkFixtureOrder(tree); len(found) != want {
			t.Errorf("%d opens: got %v, want %d problems", count, found, want)
		}
	}
}
