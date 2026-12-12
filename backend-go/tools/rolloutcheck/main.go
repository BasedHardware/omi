// Command rolloutcheck verifies the operational contracts of cmd binaries.
package main

import (
	"bytes"
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"slices"
	"strings"
	"text/tabwriter"
)

type policy struct {
	args               []string
	job, queueBaseline bool
	native             string
}

// Remove queueBaseline entries as internal/queue stops importing testing.
// No other direct importer or newly discovered command inherits the waiver.
var policies = map[string]policy{
	"listend":      {native: "production requires CGO=1 with libopus,silero; checking portable build"},
	"maintd":       {args: []string{"messaging-cleanup"}, job: true, queueBaseline: true},
	"batchshadowd": {args: []string{"serve"}, queueBaseline: true},
	"jobd":         {args: []string{"serve"}, queueBaseline: true},
	"batchreplayd": {queueBaseline: true},
	"workerd":      {queueBaseline: true},
}

type check struct {
	Warnings []string `json:"warnings,omitempty"`
	Failures []string `json:"failures,omitempty"`
}

func (c *check) warn(s string) { c.Warnings = append(c.Warnings, s) }
func (c *check) fail(s string) { c.Failures = append(c.Failures, s) }
func (c *check) status() string {
	if len(c.Failures) > 0 {
		return "FAIL"
	}
	if len(c.Warnings) > 0 {
		return "WARN"
	}
	return "PASS"
}
func (c *check) MarshalJSON() ([]byte, error) {
	type details check
	return json.Marshal(struct {
		Status string `json:"status"`
		details
	}{c.status(), details(*c)})
}

type row struct {
	Binary  string `json:"binary"`
	Build   check  `json:"build"`
	Docker  check  `json:"docker"`
	Startup check  `json:"startup"`
	Logs    check  `json:"logs"`
	Probes  check  `json:"probes"`
	Metrics check  `json:"metrics"`
}

func (r row) checks() []check {
	return []check{r.Build, r.Docker, r.Startup, r.Logs, r.Probes, r.Metrics}
}

func report(w io.Writer, rows []row, machine bool) int {
	code := 0
	t := tabwriter.NewWriter(w, 0, 0, 2, ' ', 0)
	var table strings.Builder
	table.WriteString("BINARY\tBUILD\tIMAGE\tSTART\tLOGS\tPROBES\tMETRICS\n")
	var notes []string
	for _, r := range rows {
		table.WriteString(r.Binary)
		for _, c := range r.checks() {
			table.WriteString("\t" + c.status())
			if len(c.Failures) > 0 {
				code = 1
			}
			for _, s := range c.Failures {
				notes = append(notes, r.Binary+" FAIL "+s)
			}
			for _, s := range c.Warnings {
				notes = append(notes, r.Binary+" WARN "+s)
			}
		}
		table.WriteByte('\n')
	}
	if machine {
		if err := json.NewEncoder(w).Encode(rows); err != nil {
			return 1
		}
	} else {
		if _, err := io.WriteString(t, table.String()); err != nil {
			return 1
		}
		if err := t.Flush(); err != nil {
			return 1
		}
		for _, note := range notes {
			if _, err := fmt.Fprintln(w, note); err != nil {
				return 1
			}
		}
	}
	return code
}

func main() {
	bins := flag.String("bins", "", "comma-separated cmd package names (default all main packages)")
	machine := flag.Bool("json", false, "emit JSON")
	flag.Parse()
	ctx := context.Background()
	names, err := discover(ctx, *bins)
	if err != nil || flag.NArg() != 0 {
		fmt.Fprintln(os.Stderr, "expected --bins with known cmd names:", err)
		os.Exit(2)
	}
	os.Exit(report(os.Stdout, verify(ctx, names, *bins == ""), *machine))
}

func goTool(ctx context.Context, cgo string, args ...string) ([]byte, error) {
	cmd := exec.CommandContext(ctx, "go", args...)
	cmd.Env = append(os.Environ(), "CGO_ENABLED="+cgo)
	var stderr bytes.Buffer
	cmd.Stderr = &stderr
	out, err := cmd.Output()
	if err != nil {
		return nil, fmt.Errorf("go %s: %w %s", args[0], err, strings.TrimSpace(stderr.String()))
	}
	return out, nil
}

func discover(ctx context.Context, filter string) ([]string, error) {
	// Discover both build modes so a CGO-only command cannot disappear
	// from the portable build check, or vice versa.
	var names []string
	for _, mode := range []string{"0", "1"} {
		data, err := goTool(ctx, mode, "list", "-e", "-f", `{{if eq .Name "main"}}{{.ImportPath}}{{end}}`, "./cmd/...")
		if err != nil {
			return nil, err
		}
		for p := range strings.FieldsSeq(string(data)) {
			_, name, ok := strings.Cut(p, "/cmd/")
			if ok && name != "batchcompare" { // offline JSONL diff utility
				names = append(names, name)
			}
		}
	}
	if len(names) == 0 {
		return nil, fmt.Errorf("no services found under ./cmd")
	}
	if filter != "" {
		selected := strings.Split(filter, ",")
		for i, name := range selected {
			selected[i] = strings.TrimSpace(name)
			if !slices.Contains(names, selected[i]) {
				return nil, fmt.Errorf("unknown service %q", name)
			}
		}
		names = selected
	}
	slices.Sort(names)
	return slices.Compact(names), nil
}

type pkg struct {
	ImportPath string   `json:"ImportPath"`
	Dir        string   `json:"Dir"`
	GoFiles    []string `json:"GoFiles"`
	Imports    []string `json:"Imports"`
	Module     *struct {
		Main bool `json:"Main"`
	} `json:"Module"`
}

func dependencies(ctx context.Context, target string) ([]pkg, error) {
	data, err := goTool(ctx, "0", "list", "-deps", "-json=ImportPath,Dir,GoFiles,Imports,Module", target)
	if err != nil {
		return nil, err
	}
	dec := json.NewDecoder(bytes.NewReader(data))
	var packages []pkg
	for dec.More() {
		var p pkg
		if err := dec.Decode(&p); err != nil {
			return nil, err
		}
		packages = append(packages, p)
	}
	return packages, nil
}

func hygiene(c *check, packages []pkg, p policy) {
	for _, dep := range packages {
		if !slices.Contains(dep.Imports, "testing") {
			continue
		}
		if p.queueBaseline && dep.ImportPath == "github.com/BasedHardware/omi/backend-go/internal/queue" {
			c.warn("testing via internal/queue (baseline)")
		} else {
			c.fail("testing imported by " + dep.ImportPath)
		}
	}
}

func verify(ctx context.Context, names []string, all bool) []row {
	images := inspectImages()
	var rows []row
	for _, name := range names {
		r := row{Binary: name, Docker: images[name]}
		if _, ok := images[name]; !ok {
			r.Docker.warn("no Dockerfile COPY for cmd/" + name)
		}
		verifyBinary(ctx, &r)
		rows = append(rows, r)
	}
	if !all {
		return rows
	}
	for _, name := range sortedKeys(images) {
		if c := images[name]; !slices.Contains(names, name) && c.status() == "FAIL" {
			var skipped check
			skipped.warn("no matching service")
			rows = append(rows, row{Binary: name, Docker: c, Build: skipped, Startup: skipped, Logs: skipped, Probes: skipped, Metrics: skipped})
		}
	}
	return rows
}

func verifyBinary(ctx context.Context, r *row) {
	p := policies[r.Binary]
	if p.native != "" {
		r.Build.warn(p.native)
	}
	target := "./cmd/" + r.Binary
	packages, err := dependencies(ctx, target)
	if err != nil {
		r.Build.fail(err.Error())
		r.Logs.warn("source unavailable")
		r.Metrics.warn("source unavailable")
		r.Probes.warn("source unavailable")
	} else {
		hygiene(&r.Build, packages, p)
		observe(r, packages, p)
	}
	dir, err := os.MkdirTemp("", "rolloutcheck-")
	if err == nil {
		defer func() {
			if cleanupErr := os.RemoveAll(dir); cleanupErr != nil {
				r.Build.fail(cleanupErr.Error())
			}
		}()
		_, err = goTool(ctx, "0", "build", "-o", filepath.Join(dir, "service"), target)
	}
	if err != nil {
		r.Build.fail(err.Error())
		r.Startup.fail("could not run binary")
		return
	}
	startup(ctx, r, dir, p)
}
