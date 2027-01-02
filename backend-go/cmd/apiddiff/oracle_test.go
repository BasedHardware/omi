package main

import (
	"bytes"
	"fmt"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// stubFree is sharedManifest as apid --stubs prints it.
var stubFree = strings.ReplaceAll(sharedManifest, `"mountable_in_mode"`, `"stubs":[],"mountable_in_mode"`)

// readCase reads owner's row. fields are added to the row, and an empty row leaves it out.
func readCase(method, owner, row string, status int) string {
	docs := ""
	if row != "" {
		docs = fmt.Sprintf(`"users/%s/rows/r1":{"fields":{%s}}`, owner, row)
	}
	return fmt.Sprintf(`{"method":%q,"path":"/rows/r1","headers":{"X-Owner":%q},"state":{"owner":%q,"firestore":{%s}},"python_status":%d}`,
		method, owner, owner, docs, status)
}

const (
	plainRow   = `"title":{"stringValue":"a"}`
	overdueRow = plainRow + `,"overdue":{"booleanValue":true}`
)

// A read whose answers agree can still store something different. HEAD has not even a body.
func TestSharedStateComparesWritesOfReads(t *testing.T) {
	t.Parallel()
	requireEmulator(t)
	for _, method := range []string{http.MethodGet, http.MethodHead} {
		t.Run(method, func(t *testing.T) {
			t.Parallel()
			cases := readCase(method, "u1", overdueRow, 200)
			rig{on: true}.run(t, cases, 0)
			for broken, want := range map[string]string{
				"read write skipped": "state/firestore/users~1u1~1rows~1r1/fields/state: object vs missing",
				"read write differs": "state/firestore/users~1u1~1rows~1r1/fields/state/stringValue: string value",
			} {
				r := rig{on: true, broken: broken}.run(t, cases, 1)
				result := r.Results[0]
				if result.Python.Status != 200 || result.Go.Status != 200 || result.Python.Media != result.Go.Media {
					t.Errorf("%s: the answers differ: %+v", broken, result)
				}
				got := strings.Join(result.Differences, "\n")
				if !strings.Contains(got, want) || strings.Count(got, "\n") != strings.Count(got, "\nstate/firestore/") || !strings.HasPrefix(got, "state/firestore/") {
					t.Errorf("%s: want only stored differences with %q, got:\n%s", broken, want, got)
				}
			}
		})
	}
}

// TestOracleGate runs whole case sets. Each refusal is the only thing wrong with its set.
func TestOracleGate(t *testing.T) {
	address := privateRedis(t)
	client, err := redisx.New(redisx.Config{Addr: address})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if closeErr := client.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	})
	t.Setenv("REDIS_DB_PASSWORD", "")
	requireEmulator(t)
	set := func(successes, missing int) string {
		var cases []string
		for i := range successes {
			cases = append(cases, readCase("GET", fmt.Sprintf("ok%d", i), overdueRow, 200))
		}
		for i := range missing {
			cases = append(cases, readCase("GET", fmt.Sprintf("none%d", i), "", 404))
		}
		return strings.Join(cases, "\n")
	}
	stubbed := strings.Replace(stubFree, `"stubs":[]`, `"stubs":["telemetrystore.NoNotices"]`, 1)
	exempt := map[string]string{"gate-exemptions": `[{"method":"GET","path":"/rows/{id}","min_cases":1,"no_error_case":true,"reason":"one public document"}]`}
	for _, tc := range []struct {
		name, cases, broken, manifest string
		files                         map[string]string
		flags                         []string
		refusals                      []string
		output                        string
	}{
		{name: "green", cases: set(4, 1), output: "GET /rows/{id}: oracle_green\n"},
		{name: "one 200", cases: set(1, 0), refusals: []string{"1 of at least 5 cases", "no matching 4xx case, such as 400, 403 or 404"}},
		{name: "five 200", cases: set(5, 0), refusals: []string{"no matching 4xx case, such as 400, 403 or 404"}},
		{name: "four cases", cases: set(3, 1), refusals: []string{"4 of at least 5 cases"}},
		{name: "only 404", cases: set(0, 5), refusals: []string{"no matching success case"}},
		{name: "raised minimum", cases: set(4, 1), flags: []string{"--min-cases", "6"}, refusals: []string{"5 of at least 6 cases"}},
		{name: "exempted", cases: set(1, 0), files: exempt, output: "oracle_green (exempted: one public document)"},
		{name: "silent document write", cases: readCase("GET", "late", overdueRow, 200) + "\n" + strings.ReplaceAll(set(4, 1), overdueRow, plainRow), broken: "read write skipped",
			refusals: []string{"case 1 differs: state/firestore/users~1late~1rows~1r1/fields/overdue/booleanValue: bool value (and 1 more)"}},
		{name: "unobserved Redis write", cases: set(1, 0), files: exempt, broken: "read count skipped",
			refusals: []string{"case 1 differs: state/redis/reads:ok0: object vs missing", "no matching success case"}},
		{name: "stub", cases: set(4, 1), manifest: stubbed, refusals: []string{"unit rows wires the stub telemetrystore.NoNotices behind this route"}},
		{name: "stub despite exemption", cases: set(1, 0), files: exempt, manifest: stubbed, refusals: []string{"unit rows wires the stub telemetrystore.NoNotices behind this route"}},
		{name: "stubs not reported", cases: set(4, 1), manifest: sharedManifest, refusals: []string{"the manifest does not report stubs: dump it with apid --dump-routes --stubs"}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			if _, err = client.Do(t.Context(), "FLUSHDB"); err != nil {
				t.Fatal(err)
			}
			var output bytes.Buffer
			g := rig{on: true, redis: client, redisAddr: address, broken: tc.broken, files: tc.files,
				flags: append([]string{"--oracle-gate"}, tc.flags...), manifest: tc.manifest, output: &output}
			if g.manifest == "" {
				g.manifest = stubFree
			}
			want := 0
			if tc.refusals != nil {
				want = 1
			}
			verdict := g.run(t, tc.cases, want).Routes[0].Oracle
			t.Logf("%s", output.Bytes()[strings.Index(output.String(), "GET /rows"):])
			if verdict.Green != (want == 0) || strings.Join(verdict.Refusals, "\n") != strings.Join(tc.refusals, "\n") {
				t.Errorf("green %t, refusals %q, want %q", verdict.Green, verdict.Refusals, tc.refusals)
			}
			for _, line := range append(tc.refusals, tc.output) {
				if !strings.Contains(output.String(), line) {
					t.Errorf("the output misses %q:\n%s", line, &output)
				}
			}
		})
	}
}

func TestOracleGateRefusesLooseSettings(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	write := func(name, content string) string {
		file := filepath.Join(dir, name)
		if err := os.WriteFile(file, []byte(content), 0600); err != nil {
			t.Fatal(err)
		}
		return file
	}
	cases := write("cases", readCase("GET", "u1", plainRow, 200))
	shared := []string{"--shared-state", "--firestore-emulator", "127.0.0.1:1", "--firestore-proxy", "127.0.0.1:1", "--firestore-project", "demo-refused"}
	redis := append(slices.Clone(shared), "--redis", "127.0.0.1:1")
	for name, tc := range map[string]struct {
		args   []string
		reason string
	}{
		"lower minimum":    {append(slices.Clip(redis), "--oracle-gate", "--min-cases", "4"), "only be raised"},
		"minimum, no gate": {append(slices.Clip(redis), "--min-cases", "6"), "need --oracle-gate"},
		"no redis":         {append(slices.Clip(shared), "--oracle-gate"), "needs --redis"},
		"read-only mode":   {[]string{"--oracle-gate"}, "--oracle-gate cannot be used"},
		"unknown field": {append(slices.Clip(redis), "--oracle-gate", "--gate-exemptions",
			write("field", `[{"method":"GET","path":"/rows/{id}","stubs":true,"reason":"r"}]`)), "unknown field"},
		"unknown route": {append(slices.Clip(redis), "--oracle-gate", "--gate-exemptions",
			write("route", `[{"method":"GET","path":"/other","min_cases":1,"reason":"r"}]`)), "manifest does not have"},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			var stderr bytes.Buffer
			args := append([]string{"--cases", cases, "--python-base", "http://127.0.0.1:1", "--go-base", "http://127.0.0.1:1"}, tc.args...)
			if got := run(t.Context(), args, strings.NewReader(stubFree), io.Discard, &stderr); got != 2 || !strings.Contains(stderr.String(), tc.reason) {
				t.Fatalf("exit %d, want %q: %s", got, tc.reason, &stderr)
			}
		})
	}
}
