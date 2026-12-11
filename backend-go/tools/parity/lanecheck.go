package main

import (
	"bytes"
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"path"
	"regexp"
	"sort"
	"strings"
)

// change is one path that differs between a lane's merge base and its head.
type change struct {
	// Status is git's letter: A added, M modified, D deleted, T type changed.
	Status string
	Path   string
}

// laneDiff is everything lanecheck reads from Git, so the rules below can be tested
// without a repository.
type laneDiff struct {
	changes []change
	// added maps a path to the lines the lane added to it.
	added map[string][]string
	// base and head return a file's bytes at either end; ok is false when it is absent.
	base, head func(path string) (data []byte, ok bool)
}

// violation is one reason a lane's diff may not be merged.
type violation struct{ Kind, Path, Detail string }

var (
	skipCall  = regexp.MustCompile(`\.Skip(f|Now)?\(`)
	buildTag  = regexp.MustCompile(`^\s*//\s*(go:build|\+build)\b`)
	silencers = []string{"//nolint", "// nolint", "#nosec", "lint:ignore", "lint:file-ignore"}
	// platformFile is a file name that is itself a build constraint (x_linux.go, x_arm64.go).
	platformFile = regexp.MustCompile(`_(linux|darwin|windows|freebsd|js|wasip1|amd64|arm64|arm|386|wasm)(_test)?\.go$`)
)

// lanecheck applies the merge rules to one unit's diff: it stays inside the unit's write
// scope, changes no frozen path and no other unit's corpus, leaves every recorded `then`
// alone, silences no check, adds no expect_go, and does not shrink the manifest.
func lanecheck(reg registry, unitID string, d laneDiff) ([]violation, error) {
	u, err := reg.unit(unitID)
	if err != nil {
		return nil, err
	}
	var found []violation
	corpusDir := goDir + "/parity/corpus/"
	own := corpusDir + unitID + "/"
	for _, c := range d.changes {
		other := strings.HasPrefix(c.Path, corpusDir) && !strings.HasPrefix(c.Path, own)
		switch {
		case matchAny(frozen(), c.Path):
			found = append(found, violation{"frozen", c.Path, "a harness path: only the harness lane or the captain changes it"})
		case other:
			found = append(found, violation{"other_corpus", c.Path, "another unit's corpus"})
		case !matchAny(u.scope(), c.Path):
			found = append(found, violation{"outside_scope", c.Path, "not in unit " + unitID + "'s go_paths"})
		}
		if strings.HasPrefix(c.Path, own) && strings.HasSuffix(c.Path, ".json") {
			found = append(found, corpusRules(c, d)...)
		}
		if strings.HasSuffix(c.Path, ".go") {
			found = append(found, goRules(c, d.added[c.Path])...)
		}
	}
	sort.SliceStable(found, func(i, j int) bool { return found[i].Path < found[j].Path })
	return found, nil
}

func goRules(c change, added []string) []violation {
	var found []violation
	if c.Status == "A" && platformFile.MatchString(c.Path) {
		found = append(found, violation{"build_tag", c.Path, "the file name is a build constraint"})
	}
	for _, line := range added {
		switch {
		case skipCall.MatchString(line):
			found = append(found, violation{"skip", c.Path, strings.TrimSpace(line)})
		case buildTag.MatchString(line):
			found = append(found, violation{"build_tag", c.Path, strings.TrimSpace(line)})
		default:
			for _, s := range silencers {
				if strings.Contains(line, s) {
					found = append(found, violation{"nolint", c.Path, strings.TrimSpace(line)})
					break
				}
			}
		}
	}
	return found
}

// corpusRules checks one changed JSON file of the unit's own corpus.
func corpusRules(c change, d laneDiff) []violation {
	name := path.Base(c.Path)
	if name == "openapi.json" {
		return nil
	}
	before, hadBefore := d.base(c.Path)
	after, hasAfter := d.head(c.Path)
	if name == "MANIFEST.json" {
		return manifestRules(c.Path, before, hadBefore, after, hasAfter)
	}
	if !hasAfter {
		if !hadBefore {
			return nil
		}
		var was map[string]json.RawMessage
		if err := json.Unmarshal(before, &was); err != nil {
			return []violation{{"case_unreadable", c.Path, "at base: " + err.Error()}}
		}
		if bytes.Equal(bytes.TrimSpace(was["then"]), []byte("null")) {
			return nil
		}
		return []violation{{"case_deleted", c.Path, "a recorded case was deleted"}}
	}
	var now map[string]json.RawMessage
	if err := json.Unmarshal(after, &now); err != nil {
		return []violation{{"case_unreadable", c.Path, err.Error()}}
	}
	var was map[string]json.RawMessage
	if hadBefore {
		if err := json.Unmarshal(before, &was); err != nil {
			return []violation{{"case_unreadable", c.Path, "at base: " + err.Error()}}
		}
	}
	var found []violation
	if hadBefore && !isNull(was["then"]) && !sameJSON(was["then"], now["then"]) {
		found = append(found, violation{"then_edited", c.Path, "`then` is written only by the Python recorder; this diff changes a recorded one"})
	}
	if !isNull(now["expect_go"]) && !sameJSON(was["expect_go"], now["expect_go"]) {
		found = append(found, violation{"expect_go", c.Path, "only the captain adds or edits expect_go"})
	}
	return found
}

func manifestRules(file string, before []byte, hadBefore bool, after []byte, hasAfter bool) []violation {
	if !hadBefore {
		return nil
	}
	if !hasAfter {
		return []violation{{"manifest_shrunk", file, "the manifest was deleted"}}
	}
	var was, now manifest
	if err := json.Unmarshal(before, &was); err != nil {
		return []violation{{"case_unreadable", file, "at base: " + err.Error()}}
	}
	if err := json.Unmarshal(after, &now); err != nil {
		return []violation{{"case_unreadable", file, err.Error()}}
	}
	if len(now.Cases) < len(was.Cases) {
		return []violation{{"manifest_shrunk", file, fmt.Sprintf("%d cases, was %d", len(now.Cases), len(was.Cases))}}
	}
	return nil
}

func isNull(raw json.RawMessage) bool {
	trimmed := bytes.TrimSpace(raw)
	return len(trimmed) == 0 || bytes.Equal(trimmed, []byte("null"))
}

// sameJSON compares two JSON values by content, so reformatting or reordering keys is not
// an edit.
func sameJSON(a, b json.RawMessage) bool {
	if isNull(a) || isNull(b) {
		return isNull(a) && isNull(b)
	}
	var left, right any
	if decodeJSON(a, &left) != nil || decodeJSON(b, &right) != nil {
		return false
	}
	one, errOne := json.Marshal(left)
	two, errTwo := json.Marshal(right)
	return errOne == nil && errTwo == nil && bytes.Equal(one, two)
}

// parseAdded reads `git diff -U0` output and returns the added lines of each file.
func parseAdded(diff string) map[string][]string {
	added := map[string][]string{}
	file, inHunk := "", false
	for line := range strings.SplitSeq(diff, "\n") {
		switch {
		case strings.HasPrefix(line, "diff --git "):
			file, inHunk = "", false
		case !inHunk && strings.HasPrefix(line, "+++ "):
			file = strings.TrimPrefix(strings.TrimPrefix(line, "+++ "), "b/")
		case strings.HasPrefix(line, "@@"):
			inHunk = true
		case inHunk && strings.HasPrefix(line, "+") && file != "" && file != "/dev/null":
			added[file] = append(added[file], line[1:])
		}
	}
	return added
}

// readLaneDiff measures head from its merge base with base, as a merge would.
func (t tree) readLaneDiff(ctx context.Context, base, head string) (laneDiff, string, string, error) {
	var d laneDiff
	headSHA, err := t.git(ctx, "rev-parse", "--verify", "--quiet", head+"^{commit}")
	if err != nil {
		return d, "", "", fmt.Errorf("-head %s is not a commit", head)
	}
	headSHA = strings.TrimSpace(headSHA)
	from, err := t.git(ctx, "merge-base", base, headSHA)
	if err != nil {
		return d, "", "", fmt.Errorf("-base %s shares no history with -head %s", base, head)
	}
	from = strings.TrimSpace(from)
	names, err := t.git(ctx, "-c", "core.quotepath=off", "diff", "--name-status", "--no-renames", from, headSHA)
	if err != nil {
		return d, "", "", err
	}
	for _, line := range lines(names) {
		status, file, ok := strings.Cut(line, "\t")
		if ok {
			d.changes = append(d.changes, change{Status: status[:1], Path: file})
		}
	}
	patch, err := t.git(ctx, "-c", "core.quotepath=off", "diff", "-U0", "--no-renames", "--no-color", "--no-ext-diff", from, headSHA, "--", "*.go")
	if err != nil {
		return d, "", "", err
	}
	d.added = parseAdded(patch)
	at := func(ref string) func(string) ([]byte, bool) {
		return func(file string) ([]byte, bool) {
			out, err := t.git(ctx, "show", ref+":"+file)
			return []byte(out), err == nil
		}
	}
	d.base, d.head = at(from), at(headSHA)
	return d, from, headSHA, nil
}

func cmdLanecheck(ctx context.Context, t tree, args []string, stdout, stderr io.Writer) int {
	flags := flag.NewFlagSet("lanecheck", flag.ContinueOnError)
	flags.SetOutput(stderr)
	base := flags.String("base", "", "ref the lane is merged into (measured from the merge base)")
	head := flags.String("head", "", "the lane's head")
	unitID := flags.String("unit", "", "unit id")
	if err := flags.Parse(args); err != nil || flags.NArg() != 0 || *base == "" || *head == "" || *unitID == "" {
		return setupError(stderr, fmt.Errorf("usage: parity lanecheck -base <ref> -head <ref> -unit <id>"))
	}
	reg, err := t.registry()
	if err != nil {
		return setupError(stderr, err)
	}
	diff, from, to, err := t.readLaneDiff(ctx, *base, *head)
	if err != nil {
		return setupError(stderr, err)
	}
	found, err := lanecheck(reg, *unitID, diff)
	if err != nil {
		return setupError(stderr, err)
	}
	out := &printer{w: stdout}
	for _, v := range found {
		out.f("REFUSED %s %s: %s\n", v.Kind, v.Path, v.Detail)
	}
	out.f("LANECHECK unit=%s base=%s head=%s files=%d violations=%d\n", *unitID, short(from), short(to), len(diff.changes), len(found))
	if len(found) > 0 {
		return finish(stderr, out, exitDiff)
	}
	return finish(stderr, out, exitOK)
}
