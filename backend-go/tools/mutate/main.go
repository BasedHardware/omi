// Command mutate writes seeded mutants of one port unit's Go files, so `make parity-mutate`
// can ask whether the unit's recorded cases notice a broken draft.
//
// Each mutant is one changed file and a `go build -overlay` file that swaps it in: the
// working tree never changes. A mutant that does not compile is discarded and the next
// candidate takes its place. The parity runner (tools/parity run -mutants) builds
// cmd/parityd with each overlay, replays the corpus, and can also test adapter or
// production mount packages when replay does not kill the mutant.
//
//	mutate -unit <id> -out <dir> [-seed N] [-max 20]
//
// It prints one MUTANT line per mutant and writes <dir>/plan.json. Exit status: 0 a plan was
// written, 2 it could not be (bad usage, unknown unit, no Go file, no mutant that compiles).
package main

import (
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"math/rand/v2"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
	"slices"
	"sort"
	"strings"
	"syscall"
)

const goDir = "backend-go"

// mutant is one entry of plan.json.
type mutant struct {
	ID       string `json:"id"`
	Operator string `json:"operator"`
	// File is repository-relative; Line is in the unmutated file.
	File string `json:"file"`
	Line int    `json:"line"`
	// Class is a must-kill class, or "".
	Class    string `json:"class,omitempty"`
	MustKill bool   `json:"must_kill"`
	Detail   string `json:"detail"`
	// TestPackage lists the Go package arguments for the secondary oracle.
	TestPackage string `json:"test_package,omitempty"`
	// Overlay is the absolute path of the `go build -overlay` file.
	Overlay string `json:"overlay"`
}

type plan struct {
	Unit string `json:"unit"`
	Seed uint64 `json:"seed"`
	// Sites is every place a mutant could be made; Discarded did not compile.
	Sites     int      `json:"sites"`
	Discarded int      `json:"discarded"`
	Mutants   []mutant `json:"mutants"`
}

type candidate struct {
	site
	file string
	src  []byte
}

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	err := run(ctx, os.Args[1:], os.Stdout)
	stop()
	if err != nil {
		fmt.Fprintln(os.Stderr, "mutate:", err)
		os.Exit(2)
	}
}

func run(ctx context.Context, args []string, stdout io.Writer) error {
	flags := flag.NewFlagSet("mutate", flag.ContinueOnError)
	unit := flags.String("unit", "", "unit id from parity/units.json")
	out := flags.String("out", "", "directory to write the mutants and plan.json into")
	seed := flags.Uint64("seed", 1, "seed of the mutant selection")
	limit := flags.Int("max", 20, "most mutants to write")
	if err := flags.Parse(args); err != nil {
		return err
	}
	if *unit == "" || *out == "" || flags.NArg() != 0 || *limit < 1 {
		return errors.New("usage: mutate -unit <id> -out <dir> [-seed N] [-max 20]")
	}
	root, err := findRoot(".")
	if err != nil {
		return err
	}
	all, files, err := candidates(root, *unit)
	if err != nil {
		return err
	}
	outDir, err := filepath.Abs(*out)
	if err != nil {
		return err
	}
	if err = os.RemoveAll(outDir); err != nil {
		return err
	}
	result := plan{Unit: *unit, Seed: *seed, Sites: len(all), Mutants: []mutant{}}
	for _, c := range order(all, *seed) {
		if len(result.Mutants) >= *limit || ctx.Err() != nil {
			break
		}
		m, built, tryErr := try(ctx, root, outDir, fmt.Sprintf("%02d", len(result.Mutants)+1), c)
		if tryErr != nil {
			return tryErr
		}
		if !built {
			result.Discarded++
			continue
		}
		result.Mutants = append(result.Mutants, m)
		if _, err = fmt.Fprintf(stdout, "MUTANT %s %s %s:%d %s\n", m.ID, m.Operator, m.File, m.Line, orDash(m.Class)); err != nil {
			return err
		}
	}
	if err = ctx.Err(); err != nil {
		return err
	}
	if len(result.Mutants) == 0 {
		return fmt.Errorf("unit %s: %d mutation site(s) in %d file(s), none compiles", *unit, len(all), files)
	}
	data, err := json.MarshalIndent(result, "", "  ")
	if err != nil {
		return err
	}
	if err = os.WriteFile(filepath.Join(outDir, "plan.json"), append(data, '\n'), 0o600); err != nil {
		return err
	}
	_, err = fmt.Fprintf(stdout, "MUTANTS unit=%s seed=%d sites=%d written=%d discarded=%d plan=%s\n",
		*unit, *seed, len(all), len(result.Mutants), result.Discarded, filepath.Join(outDir, "plan.json"))
	return err
}

// candidates lists every mutation site of the unit's Go files, and how many files there are.
func candidates(root, unit string) ([]candidate, int, error) {
	files, err := unitFiles(root, unit)
	if err != nil {
		return nil, 0, err
	}
	var all []candidate
	for _, file := range files {
		src, readErr := os.ReadFile(filepath.Join(root, filepath.FromSlash(file)))
		if readErr != nil {
			return nil, 0, readErr
		}
		found, parseErr := findSites(file, src)
		if parseErr != nil {
			return nil, 0, parseErr
		}
		for _, s := range found {
			all = append(all, candidate{site: s, file: file, src: src})
		}
	}
	return all, len(files), nil
}

// try writes one candidate as mutant id and keeps it only if its package still compiles.
func try(ctx context.Context, root, outDir, id string, c candidate) (mutant, bool, error) {
	dir := filepath.Join(outDir, id)
	overlay, err := writeMutant(root, dir, c)
	if err != nil {
		return mutant{}, false, err
	}
	if !compiles(ctx, root, c.file, overlay) {
		return mutant{}, false, os.RemoveAll(dir)
	}
	return mutant{
		ID: id, Operator: c.Operator, File: c.file, Line: c.Line, Class: c.Class, MustKill: c.Class != "",
		Detail: c.Detail, TestPackage: secondaryOracle(c.file, c.Class), Overlay: overlay,
	}, true, nil
}

func secondaryOracle(file, class string) string {
	if class != "" {
		return ""
	}
	rel := strings.TrimPrefix(file, goDir+"/")
	switch rel {
	case "internal/api/entitlements/rules/plan.go":
		// Phone Calls uses these rules through Plans.Plan. The six Entitlements
		// replay routes never call that port.
		return packagePath(file) + " ./internal/adapters/entitlementstore"
	case "internal/api/edge/staticmap.go":
		// Single-request replay cannot schedule a cache fill between reads or
		// distinguish two identical Redis writes from one.
		return packagePath(file)
	}
	if strings.HasPrefix(rel, "internal/adapters/") ||
		(filepath.Dir(rel) == "cmd/apid" && strings.HasPrefix(filepath.Base(rel), "mount_")) {
		return packagePath(file)
	}
	return ""
}

func packagePath(file string) string {
	return "./" + filepath.ToSlash(filepath.Dir(strings.TrimPrefix(file, goDir+"/")))
}

func orDash(text string) string {
	if text == "" {
		return "-"
	}
	return text
}

// order draws candidates round-robin over the operators, each operator's candidates
// shuffled by the seed with its must-kill ones first: a small budget still holds every
// operator, and the same seed always gives the same mutants.
func order(all []candidate, seed uint64) []candidate {
	rng := rand.New(rand.NewPCG(seed, 0x9e3779b97f4a7c15))
	groups := map[string][]candidate{}
	for _, c := range all {
		groups[c.Operator] = append(groups[c.Operator], c)
	}
	for _, operator := range operators() {
		group := groups[operator]
		rng.Shuffle(len(group), func(i, j int) { group[i], group[j] = group[j], group[i] })
		sort.SliceStable(group, func(i, j int) bool { return group[i].Class != "" && group[j].Class == "" })
	}
	var out []candidate
	for round := 0; len(out) < len(all); round++ {
		for _, operator := range operators() {
			if round < len(groups[operator]) {
				out = append(out, groups[operator][round])
			}
		}
	}
	return out
}

// writeMutant writes the mutated file and its overlay into dir and returns the overlay's path.
func writeMutant(root, dir string, c candidate) (string, error) {
	if err := os.MkdirAll(dir, 0o750); err != nil {
		return "", err
	}
	// The overlay maps source paths; the backing file is build data.
	mutated := filepath.Join(dir, filepath.Base(c.file)+".overlay")
	if err := os.WriteFile(mutated, apply(c.src, c.site), 0o600); err != nil {
		return "", err
	}
	original := filepath.Join(root, filepath.FromSlash(c.file))
	data, err := json.Marshal(map[string]map[string]string{"Replace": {original: mutated}})
	if err != nil {
		return "", err
	}
	overlay := filepath.Join(dir, "overlay.json")
	return overlay, os.WriteFile(overlay, data, 0o600)
}

// compiles reports whether the mutated file's package still builds.
func compiles(ctx context.Context, root, file, overlay string) bool {
	cmd := exec.CommandContext(ctx, "go", "build", "-overlay", overlay, "-o", os.DevNull, packagePath(file))
	cmd.Dir = filepath.Join(root, goDir)
	return cmd.Run() == nil
}

// findRoot walks up from dir to the repository root: the directory holding backend-go/go.mod.
func findRoot(dir string) (string, error) {
	abs, err := filepath.Abs(dir)
	if err != nil {
		return "", err
	}
	for at := abs; ; at = filepath.Dir(at) {
		if _, err := os.Stat(filepath.Join(at, goDir, "go.mod")); err == nil {
			return at, nil
		}
		if at == filepath.Dir(at) {
			return "", fmt.Errorf("no %s/go.mod above %s", goDir, abs)
		}
	}
}

// unitFiles lists the unit's Go source files, repository-relative: every non-test .go file
// under backend-go that one of the unit's go_paths matches. A registered slice
// may narrow that inventory to the files exercised by its mounted routes.
func unitFiles(root, unit string) ([]string, error) {
	data, err := os.ReadFile(filepath.Join(root, goDir, "parity", "units.json"))
	if err != nil {
		return nil, err
	}
	var registry struct {
		Units map[string]struct {
			GoPaths       []string `json:"go_paths"`
			MutationPaths []string `json:"mutation_paths"`
		} `json:"units"`
	}
	if err := json.Unmarshal(data, &registry); err != nil {
		return nil, fmt.Errorf("parity/units.json: %w", err)
	}
	entry, ok := registry.Units[unit]
	if !ok {
		return nil, fmt.Errorf("unit %q is not in parity/units.json", unit)
	}
	var files []string
	for _, top := range []string{"internal", "cmd"} {
		err := filepath.WalkDir(filepath.Join(root, goDir, top), func(path string, d os.DirEntry, err error) error {
			if err != nil || d.IsDir() || !strings.HasSuffix(path, ".go") || strings.HasSuffix(path, "_test.go") {
				return err
			}
			rel, err := filepath.Rel(filepath.Join(root, goDir), path)
			if err != nil {
				return err
			}
			rel = filepath.ToSlash(rel)
			if len(entry.MutationPaths) > 0 && !slices.Contains(entry.MutationPaths, rel) {
				return nil
			}
			for _, glob := range entry.GoPaths {
				if matchGlob(glob, rel) {
					files = append(files, goDir+"/"+rel)
					break
				}
			}
			return nil
		})
		if err != nil {
			return nil, err
		}
	}
	if len(files) == 0 {
		return nil, fmt.Errorf("unit %s: no Go file matches its go_paths", unit)
	}
	if len(entry.MutationPaths) > 0 && len(files) != len(entry.MutationPaths) {
		return nil, fmt.Errorf("unit %s: mutation_paths must name distinct owned Go source files", unit)
	}
	sort.Strings(files)
	return files, nil
}

// matchGlob reports whether a slash-separated path matches a glob in which "**" stands for
// any number of path segments and "*" for any run of characters inside one segment. It is
// the registry's glob, as tools/parity reads it: a tool imports nothing from the module.
func matchGlob(glob, path string) bool {
	return matchSegments(strings.Split(glob, "/"), strings.Split(path, "/"))
}

func matchSegments(glob, path []string) bool {
	if len(glob) == 0 {
		return len(path) == 0
	}
	if glob[0] == "**" {
		for skip := 0; skip <= len(path); skip++ {
			if matchSegments(glob[1:], path[skip:]) {
				return true
			}
		}
		return false
	}
	if len(path) == 0 {
		return false
	}
	if ok, err := filepath.Match(glob[0], path[0]); err != nil || !ok {
		return false
	}
	return matchSegments(glob[1:], path[1:])
}
