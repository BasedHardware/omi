package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"go/parser"
	"go/token"
	"os"
	"path/filepath"
	"regexp"
	"runtime"
	"slices"
	"strconv"
	"strings"
	"testing"
	"time"
)

func write(t *testing.T, file, body string) {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(file), 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(file, []byte(body), 0600); err != nil {
		t.Fatal(err)
	}
}

func TestDiscovery(t *testing.T) {
	t.Chdir(t.TempDir())
	t.Setenv("GOWORK", "off")
	write(t, "go.mod", "module example.org/test\n\ngo 1.26\n")
	for _, name := range []string{"apid", "gatewayd", "batchcompare"} {
		write(t, "cmd/"+name+"/main.go", "package main;func main(){}")
	}
	write(t, "cmd/lib/lib.go", "package lib")
	write(t, "cmd/native/main.go", "package main;import \"C\";func main(){}")
	names, err := discover(t.Context(), "")
	if err != nil || !slices.Equal(names, []string{"apid", "gatewayd", "native"}) {
		t.Fatal(names, err)
	}
	names, err = discover(t.Context(), "apid, apid")
	if err != nil || !slices.Equal(names, []string{"apid"}) {
		t.Fatal(names, err)
	}
	if _, err := discover(t.Context(), "nope"); err == nil {
		t.Fatal("accepted unknown binary")
	}
	r := row{Binary: "native"}
	verifyBinary(t.Context(), &r)
	if r.Build.status() != "FAIL" || r.Startup.status() != "FAIL" {
		t.Fatal(r)
	}
}

func TestHygiene(t *testing.T) {
	for _, tc := range []struct{ importer, dep, want string }{
		{"cmd/workerd", "testing", "FAIL"},
		{"internal/queue", "testing", "FAIL"},
		{"cmd/future", "testing/fstest", "PASS"},
	} {
		var c check
		hygiene(&c, []pkg{{ImportPath: "github.com/BasedHardware/omi/backend-go/" + tc.importer, Imports: []string{tc.dep}}})
		if c.status() != tc.want {
			t.Errorf("%v: %v", tc, c)
		}
	}
}

func TestDocker(t *testing.T) {
	t.Chdir(t.TempDir())
	write(t, "cmd/example/main.go", "package main")
	write(t, ".dockerignore", "**\n!cmd/\n!cmd/example/\n!cmd/example/*.go\n")
	const good = "FROM --platform=$BUILDPLATFORM golang:1.27-bookworm AS build\nCOPY cmd/example ./cmd/example\nFROM scratch\nCOPY --from=build /example /example\nUSER nonroot\n"
	for _, tc := range []struct {
		name, body string
		pass       bool
	}{
		{"good", good, true},
		{"numeric", strings.Replace(good, "nonroot", "65532:65532", 1), true},
		{"latest", strings.Replace(good, "1.27-bookworm", "latest", 1), false},
		{"untagged", strings.Replace(good, ":1.27-bookworm", "", 1), false},
		{"missing user", strings.TrimSuffix(good, "USER nonroot\n"), false},
		{"root", good + "USER root", false},
		{"builder only", "FROM golang:1.27\nUSER nonroot\nFROM scratch", false},
		{"env", good + "COPY .env.prod /app", false},
		{"json", good + `COPY ["config/credentials.json","/app"]`, false},
		{"stage", good + "COPY --from=build /secrets/key /app", false},
		{"broad", good + "COPY . /src", false},
		{"continuation", good + "copy --chown=1000 \\\n .env /src", false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			im := inspectImage("Dockerfile", tc.body)
			if (len(im.Failures) == 0) != tc.pass {
				t.Fatal(im)
			}
		})
	}
	write(t, "Dockerfile", good)
	if c := inspectImages()["example"]; c.status() != "PASS" {
		t.Fatal(c)
	}
	write(t, ".dockerignore", "**\n!cmd/\n")
	if c := inspectImages()["example"]; c.status() != "FAIL" {
		t.Fatal(c)
	}
	write(t, "Dockerfile.dockerignore", "**\n!cmd/example/**\ncmd/example/main.go")
	if c := inspectImages()["example"]; c.status() != "FAIL" {
		t.Fatal(c)
	}
	write(t, "Dockerfile.dockerignore", "**\n!cmd/\n!cmd/example/*.txt")
	if c := inspectImages()["example"]; c.status() != "FAIL" {
		t.Fatal(c)
	}
	write(t, "Dockerfile.dockerignore", "**\n!cmd/\n!/cmd/example/*.go")
	if c := inspectImages()["example"]; c.status() != "PASS" {
		t.Fatal(c)
	}
	write(t, "Dockerfile.dockerignore", "")
	write(t, "cmd/example/.env", "fake")
	if c := inspectImages()["example"]; c.status() != "FAIL" {
		t.Fatal(c)
	}
}

func TestPinning(t *testing.T) {
	hash := "@sha256:" + strings.Repeat("a", 64)
	for ref, want := range map[string]bool{
		"host:5000/image":    false,
		"base" + hash:        true,
		"base:latest" + hash: false,
		"foo:edge":           false,
		"foo:v3.4":           true,
		"base@sha256:bad":    false,
		"base:1":             false,
		"base:18":            false,
	} {
		if pinned(ref) != want {
			t.Error(ref)
		}
	}
}

func TestStartupOutput(t *testing.T) {
	if !jsonLogs([]byte(`{"message":"err","time":"t","severity":"ERROR"}`)) ||
		jsonLogs([]byte(`{"message":"err","severity":"ERROR"}`)) ||
		jsonLogs([]byte(`{"message":"err","time":"t","level":"ERROR"}`)) {
		t.Fatal("expected complete Cloud Logging fields")
	}
	for _, out := range []string{"panic: broken", "fatal error: deadlock", "goroutine 1 [running]:", "file.go:12 +0x9", "runtime stack:"} {
		if validate([]byte(out), 2, 1, 2) == nil {
			t.Error(out)
		}
	}
	if validate(nil, 0, 1, 2) == nil || validate(nil, 2, 1) == nil || validate(nil, 2, 1, 2) != nil || validate(nil, 1, 1) != nil {
		t.Fatal("exit contract")
	}
	if !jsonLogs([]byte(`{"msg":"err","time":"t","level":"ERROR"}`)) || jsonLogs([]byte("{}")) || jsonLogs([]byte("text")) {
		t.Fatal("log contract")
	}
}

func TestIsolatedExecution(t *testing.T) {
	dir := t.TempDir()
	t.Setenv("ROLLOUT_TEST", "must not leak")
	write(t, filepath.Join(dir, "main.go"), `package main
 import ("os";"net";"time")
 func main(){
 if os.Getenv("ROLLOUT_TEST")!=""||os.Getenv("PATH")==""{os.Exit(3)}
 if len(os.Args)>1{
 switch os.Args[1]{
 case "hang":time.Sleep(time.Minute)
 case "socket":net.Listen("tcp","127.0.0.1:0")
 case "--help":os.Exit(0)
 case "replay":os.Exit(2)
 case "panic":panic("bad")
 }
 }
 os.Exit(1)
 }`)
	if _, err := goTool(t.Context(), "0", "build", "-o", filepath.Join(dir, "service"), filepath.Join(dir, "main.go")); err != nil {
		t.Fatal(err)
	}
	replay := policies["batchreplayd"]
	replay.args = []string{"replay"}
	for _, tc := range []struct {
		p    policy
		want string
	}{
		{policy{}, "PASS"},
		{replay, "PASS"},
		{policies["batchreplayd"], "FAIL"},
		{policy{args: replay.args}, "FAIL"},
		{policy{helpExits: []int{2}}, "FAIL"},
		{policies["pushd"], "WARN"},
	} {
		var r row
		startup(t.Context(), &r, dir, tc.p)
		if r.Startup.status() != tc.want {
			t.Errorf("%s %+v: %+v", runtime.GOARCH, tc, r)
		}
	}
	for _, arg := range []string{"socket", "panic"} {
		if _, err := execute(t.Context(), dir, []string{arg}, 1, 2); err == nil {
			t.Error(arg)
		}
	}
	ctx, cancel := context.WithTimeout(t.Context(), 100*time.Millisecond)
	defer cancel()
	if _, err := execute(ctx, dir, []string{"hang"}, 1); !errors.Is(err, context.DeadlineExceeded) {
		t.Fatal(err)
	}
}

func TestObservability(t *testing.T) {
	for _, tc := range []struct{ name, src, logs, probes, metrics string }{
		{"apid", `const metric="omi_"+"requests"; func f(){slog.NewJSONHandler(w,nil);mux.HandleFunc("GET /healthz",h);mux.Handle("/readyz",h);_=prometheus.CounterOpts{Name:metric}}`, "PASS", "PASS", "PASS"},
		{"gatewayd", `func f(){slog.NewTextHandler(w,nil);_=prometheus.GaugeOpts{Name:"requests"};_= "/readyz"}`, "WARN", "WARN", "FAIL"},
		{"listend", `func f(){slog.Error("e");mux.Handle("/healthz",h);mux.Handle("/readyz",h);_=prometheus.CounterOpts{Namespace:"omi",Name:name}}`, "WARN", "PASS", "PASS"},
		{"workerd", `func f(){slog.NewJSONHandler(w,nil);slog.Warn("oops");mux.Handle("/livez",h);mux.Handle("/readyz",h);prometheus.NewDesc("bad",help,nil,nil)}`, "WARN", "PASS", "FAIL"},
		{"pushd", `func f(){slog.NewJSONHandler(w,nil);mux.Handle("/livez",h);mux.Handle("/readyz",h);_=prometheus.GaugeOpts{Name:"pusher_ready"}}`, "PASS", "PASS", "PASS"},
		{"pushd", `func f(){slog.NewJSONHandler(w,nil);mux.Handle("/livez",h);mux.Handle("/readyz",h);_=prometheus.GaugeOpts{Name:"ready"}}`, "PASS", "PASS", "FAIL"},
		{"maintd", `func f(){slog.NewJSONHandler(w,nil)}`, "PASS", "PASS", "PASS"},
		{"future", `// mux.Handle("/readyz",h)`, "WARN", "WARN", "WARN"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			f, err := parser.ParseFile(token.NewFileSet(), "fixture.go", "package main\n"+tc.src, parser.SkipObjectResolution)
			if err != nil {
				t.Fatal(err)
			}
			ev := evidence{routes: map[string]bool{}}
			ev.scan(f, true)
			r := row{Binary: tc.name}
			ev.assess(&r, policies[tc.name])
			if r.Logs.status() != tc.logs || r.Probes.status() != tc.probes || r.Metrics.status() != tc.metrics {
				t.Fatal(r)
			}
		})
	}
}

func TestReport(t *testing.T) {
	var buf bytes.Buffer
	r := row{Binary: "example"}
	r.Logs.warn("text")
	if report(&buf, []row{r}, false) != 0 || !strings.Contains(buf.String(), "WARN") {
		t.Fatal(buf.String())
	}
	buf.Reset()
	r.Build.fail("broken")
	if report(&buf, []row{r}, true) != 1 || !json.Valid(buf.Bytes()) || !strings.Contains(buf.String(), `"status":"FAIL"`) {
		t.Fatal(buf.String())
	}
}

func TestRolloutAuditProbeCoverage(t *testing.T) {
	t.Parallel()
	audit, err := os.ReadFile("../../docs/ports/rollout-readiness-audit.md")
	if err != nil {
		t.Fatal(err)
	}
	matrix, _, _ := strings.Cut(string(audit), "## Release matrix")
	commands, err := os.ReadDir("../../cmd")
	if err != nil {
		t.Fatal(err)
	}
	for _, cmd := range commands {
		if cmd.IsDir() && !strings.Contains(matrix, "\n| "+cmd.Name()+" | ") {
			t.Errorf("missing probe matrix row for %s", cmd.Name())
		}
	}
	if !strings.Contains(matrix, "| listend | /healthz | /readyz |") {
		t.Error("relay probe contract missing")
	}
}

func TestRelayAuditCitations(t *testing.T) {
	audit, err := os.ReadFile("../../docs/ports/rollout-readiness-audit.md")
	if err != nil {
		t.Fatal(err)
	}
	source, err := os.ReadFile("../../cmd/listend/main.go")
	if err != nil {
		t.Fatal(err)
	}
	lines := strings.Split(string(source), "\n")
	// Every cited range must cover the relay code the audit describes.
	anchors := []string{`mux.Handle("/metrics"`, "drainJitter", "func (s *server) serve(", "func newServer(", "os.ReadFile(cfg.modelPath)", "registry.MustRegister("}
	ranges := regexp.MustCompile(`cmd/listend/main.go:([0-9,-]+)`)
	var cited []string
	for _, match := range ranges.FindAllStringSubmatch(string(audit), -1) {
		for span := range strings.SplitSeq(match[1], ",") {
			start, end, _ := strings.Cut(span, "-")
			first, e := strconv.Atoi(start)
			last, e2 := strconv.Atoi(end)
			if e != nil || e2 != nil || first < 1 || last < first || last > len(lines) {
				t.Fatal(span)
			}
			cited = append(cited, strings.Join(lines[first-1:last], "\n"))
		}
	}
	if len(cited) != len(anchors) {
		t.Fatalf("got %d relay citation ranges, expected %d", len(cited), len(anchors))
	}
	for i, anchor := range anchors {
		if !strings.Contains(cited[i], anchor) {
			t.Errorf("relay citations miss %q", anchor)
		}
	}
}
