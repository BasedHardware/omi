package main

import (
	"fmt"
	"go/ast"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"sort"
	"strings"
)

const (
	maxFileLines   = 500
	maxAgentsLines = 60
)

// directives are comment prefixes that silence a check. None is allowed: fix the code, or
// change the rule where the change is reviewed.
var directives = []string{"nolint", "#nosec", "lint:ignore", "lint:file-ignore"}

var (
	testName      = regexp.MustCompile("`(Test[A-Z][A-Za-z0-9_]*)`")
	migrationName = regexp.MustCompile(`^\d{3}_[a-z0-9_]+\.sql$`)
)

func checkDocs(t *tree) []string {
	var problems []string
	tests := map[string]bool{}
	type counts struct{ sources, tests int }
	packages := map[string]*counts{}
	for _, s := range t.sources {
		problems = append(problems, fileRules(s)...)
		if packages[s.dir] == nil {
			packages[s.dir] = &counts{}
		}
		if !s.test {
			packages[s.dir].sources++
			continue
		}
		for _, name := range testFunctions(s) {
			tests[name] = true
			packages[s.dir].tests++
		}
	}
	for dir, c := range packages {
		if c.sources > 0 && c.tests == 0 && needsTests(dir) {
			problems = append(problems, fmt.Sprintf(
				"%s: no test function: every package ships with tests for the behaviour it adds", dir))
		}
		if needsReadme(dir) && strings.TrimSpace(t.readmes[dir+"/README.md"]) == "" {
			problems = append(problems, fmt.Sprintf(
				"%s: no README.md: a package that owns rules lists each rule with the test that enforces it", dir))
		}
	}
	for path, text := range t.readmes {
		for _, match := range testName.FindAllStringSubmatch(text, -1) {
			if !tests[match[1]] {
				problems = append(problems, fmt.Sprintf(
					"%s: names test %s, which does not exist: a rule is enforced by a test that is really there",
					path, match[1]))
			}
		}
	}
	for _, path := range t.migrations {
		if !migrationName.MatchString(filepath.Base(path)) {
			problems = append(problems, fmt.Sprintf(
				"%s: migration files are named NNN_description.sql so they apply in one order everywhere", path))
		}
	}
	problems = append(problems, designRule(t)...)
	return append(problems, agentsRule(t.root)...)
}

func fileRules(s source) []string {
	var problems []string
	for _, group := range s.file.Comments {
		for _, comment := range group.List {
			text := strings.TrimSpace(strings.TrimLeft(comment.Text, "/*"))
			for _, directive := range directives {
				if strings.HasPrefix(text, directive) {
					problems = append(problems, s.at(comment.Pos(),
						"suppression %q is not allowed: fix the code, or change the rule in .golangci.yml", directive))
				}
			}
		}
	}
	if s.lines > maxFileLines {
		problems = append(problems, fmt.Sprintf(
			"%s: %d lines, over the limit of %d: split it so one file can be read in one pass",
			s.path, s.lines, maxFileLines))
	}
	return problems
}

// testFunctions lists the Test functions declared in a test file.
func testFunctions(s source) []string {
	var names []string
	for _, decl := range s.file.Decls {
		fn, ok := decl.(*ast.FuncDecl)
		if ok && fn.Recv == nil && strings.HasPrefix(fn.Name.Name, "Test") && fn.Type.Params.NumFields() == 1 {
			names = append(names, fn.Name.Name)
		}
	}
	return names
}

// needsTests is false for binaries, for the conformance port (covered by the kit and
// replaced, not grown), and for test-helper packages.
func needsTests(dir string) bool {
	r := roleOf(dir)
	return r != roleNone && r != roleRoot && r != roleConformance && !strings.HasSuffix(dir, "test")
}

// needsReadme is true for the queue, each family, each stream family, each API unit and each
// adapter: the packages that own rules an agent must find before changing them.
func needsReadme(dir string) bool {
	parts := strings.Split(dir, "/")
	switch roleOf(dir) {
	case roleQueue, roleFamily:
		return len(parts) == 2
	case roleAdapter, roleStream, roleAPI:
		return len(parts) == 3
	case roleNone, roleRoot, roleTool, rolePlatform, roleRules, roleConformance:
		return false
	}
	return false
}

func agentsRule(root string) []string {
	path := filepath.Join(root, "AGENTS.md")
	data, err := os.ReadFile(path)
	if err != nil {
		return []string{"AGENTS.md: missing: it is the map an agent reads first"}
	}
	if lines := strings.Count(string(data), "\n"); lines > maxAgentsLines {
		return []string{fmt.Sprintf(
			"AGENTS.md: %d lines, over the limit of %d: it is a map, not a manual; move detail next to the code",
			lines, maxAgentsLines)}
	}
	return nil
}

const (
	// portDocs holds one directory of documents per ported unit.
	portDocs = "docs/ports"
	// designNote is the note a unit writes before its code.
	designNote = "DESIGN.md"
)

// designHeadings are the sections a unit's DESIGN note must have. They are the two an agent
// skips when it ports the happy path: the state Python keeps without saying so, and what is
// durable at each point where the process can die or two actors can interleave.
var designHeadings = []string{"Implicit state", "Crash and race table"}

var heading = regexp.MustCompile(`(?m)^#{1,6}[ \t]+(.+)$`)

// designRule requires docs/ports/<unit>/DESIGN.md, with the headings above, for every
// directory under internal/api that holds Go code. The docs directory is the Go directory's
// name, optionally with hyphens: internal/api/latefees is described by docs/ports/late-fees,
// because a unit's name may have a hyphen and a Go package directory should not.
func designRule(t *tree) []string {
	units := map[string]bool{}
	for _, s := range t.sources {
		parts := strings.Split(s.dir, "/")
		if len(parts) >= 3 && parts[0] == "internal" && parts[1] == apiDir {
			units[parts[2]] = true
		}
	}
	var problems []string
	for unit := range units {
		var notes []string
		for name := range t.designs {
			if strings.ReplaceAll(name, "-", "") == unit {
				notes = append(notes, name)
			}
		}
		sort.Strings(notes)
		if len(notes) == 0 {
			problems = append(problems, fmt.Sprintf(
				"internal/%s/%s: no %s/%s/%s: an HTTP unit ships its DESIGN note before its code, so the reads, "+
					"writes, implicit state and crash points are stated where the next agent will look",
				apiDir, unit, portDocs, unit, designNote))
			continue
		}
		for _, name := range notes {
			problems = append(problems, missingHeadings(name, t.designs[name])...)
		}
	}
	return problems
}

func missingHeadings(unit, text string) []string {
	var titles []string
	for _, match := range heading.FindAllStringSubmatch(text, -1) {
		titles = append(titles, strings.ToLower(match[1]))
	}
	var problems []string
	for _, want := range designHeadings {
		if !slices.ContainsFunc(titles, func(title string) bool { return strings.Contains(title, strings.ToLower(want)) }) {
			problems = append(problems, fmt.Sprintf(
				"%s/%s/%s: no heading %q: say what state the Python keeps implicitly, and what is durable at "+
					"each step where the process can die or two actors can interleave",
				portDocs, unit, designNote, want))
		}
	}
	return problems
}
