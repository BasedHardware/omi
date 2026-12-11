package main

import (
	"strings"
	"testing"
)

func TestDesignRuleUsesRegisteredAPIDirectories(t *testing.T) {
	t.Parallel()
	files := clean()
	files["parity/units.json"] = `{"units":{
		"conversations-read":{"go_paths":["internal/api/conversations/**"]},
		"conversations-write":{"go_paths":["internal/api/conversationwrites/**"]}
	}}`
	for pkg, unit := range map[string]string{
		"conversations": "conversations-read", "conversationwrites": "conversations-write",
	} {
		dir := "internal/api/" + pkg + "/"
		files[dir+"unit.go"] = "package " + pkg + "\n"
		files[dir+"unit_test.go"] = testFile(pkg, "RegisteredDesign")
		files[dir+"README.md"] = "# Unit\n"
		files["docs/ports/"+unit+"/DESIGN.md"] = designFixture
	}
	if found := problems(t, files); len(found) != 0 {
		t.Fatalf("unexpected diagnostics:\n%s", strings.Join(found, "\n"))
	}
	delete(files, "docs/ports/conversations-write/DESIGN.md")
	files["docs/ports/conversationwrites/DESIGN.md"] = designFixture
	found := problems(t, files)
	expect(t, found, "internal/api/conversationwrites: no docs/ports/conversations-write/DESIGN.md")
	if len(found) != 1 {
		t.Fatalf("unexpected diagnostics:\n%s", strings.Join(found, "\n"))
	}
}
