// Command apiddiff compares manifest-approved requests on two local servers.
package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"mime"
	"net/http"
	"net/url"
	"os"
	"strings"
	"sync"
	"text/tabwriter"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/apiddiff"
)

type config struct {
	requireCoverage, coverageOnly        bool
	python, goBase, manifest, cases, out string
	workers                              int
	timeout                              time.Duration
	shared                               sharedConfig
}

func main() { os.Exit(run(context.Background(), os.Args[1:], os.Stdin, os.Stdout, os.Stderr)) }

func run(ctx context.Context, args []string, in io.Reader, out, stderr io.Writer) int {
	var c config
	f := flag.NewFlagSet("apiddiff", flag.ContinueOnError)
	f.SetOutput(stderr)
	f.StringVar(&c.python, "python-base", "", "Python loopback HTTP(S) origin")
	f.StringVar(&c.goBase, "go-base", "", "Go loopback HTTP(S) origin")
	f.StringVar(&c.manifest, "manifest", "-", "apid read-only route dump (- for stdin)")
	f.StringVar(&c.cases, "cases", "", "JSON array or JSONL file")
	f.StringVar(&c.out, "json-out", "", "optional report file")
	f.BoolVar(&c.requireCoverage, "require-coverage", false, "fail if any eligible route has no cases")
	f.BoolVar(&c.coverageOnly, "coverage-only", false, "validate case coverage without dispatch (requires --require-coverage and no origins)")
	f.IntVar(&c.workers, "concurrency", 4, "concurrent requests (1-64)")
	f.DurationVar(&c.timeout, "timeout", 5*time.Second, "per-request timeout")
	c.shared.register(f)
	if err := f.Parse(args); err != nil {
		if errors.Is(err, flag.ErrHelp) {
			return 0
		}
		return 2
	}
	if f.NArg() != 0 || c.workers < 1 || c.workers > 64 || c.timeout <= 0 || c.cases == "" || c.cases == "-" && c.manifest == "-" {
		f.Usage()
		return 2
	}
	if c.coverageOnly && (!c.requireCoverage || c.python != "" || c.goBase != "" || c.out != "") {
		f.Usage()
		return 2
	}
	if err := c.shared.check(f); err != nil {
		if _, writeErr := fmt.Fprintln(stderr, err); writeErr != nil {
			return 2
		}
		return 2
	}
	report, err := execute(ctx, c, in)
	if err == nil {
		err = writeReport(out, c.out, report)
	}
	if err != nil {
		if _, writeErr := fmt.Fprintln(stderr, err); writeErr != nil {
			return 2
		}
		return 2
	}
	if report.Failed != 0 || report.Refused || c.requireCoverage && report.Uncovered > 0 {
		return 1
	}
	return 0
}

func execute(ctx context.Context, c config, in io.Reader) (apiddiff.Report, error) {
	var empty apiddiff.Report
	data, err := load(c.manifest, in)
	if err != nil {
		return empty, err
	}
	var routes []apiddiff.Route
	if err = json.Unmarshal(data, &routes); err != nil {
		return empty, err
	}
	data, err = load(c.cases, in)
	if err != nil {
		return empty, err
	}
	if c.shared.enabled {
		return executeShared(ctx, c, routes, data)
	}
	cases, err := parseCases[requestCase](data)
	if err != nil {
		return empty, err
	}
	if err = validate(routes, cases); err != nil {
		return empty, err
	}

	if c.coverageOnly {
		// Never manufacture observations or report an unexecuted case as a match.
		return coverage(routes, cases), nil
	}
	py, err := localBase(c.python)
	if err != nil {
		return empty, fmt.Errorf("python-base: %w", err)
	}
	g, err := localBase(c.goBase)
	if err != nil {
		return empty, fmt.Errorf("go-base: %w", err)
	}
	client := localClient(c.timeout)
	defer client.CloseIdleConnections()
	results := make([]apiddiff.Result, len(cases))
	jobs := make(chan int)
	var wg sync.WaitGroup
	for range min(c.workers, len(cases)) {
		wg.Go(func() {
			for i := range jobs {
				item := cases[i]
				a := fetch(ctx, client, py, item)
				b := fetch(ctx, client, g, item)
				diffs := apiddiff.Compare(a, b)
				a.Body, b.Body = nil, nil
				results[i] = apiddiff.Result{Case: i + 1, RouteIndex: item.route, Python: a, Go: b, Differences: diffs}
			}
		})
	}
	for i := range cases {
		jobs <- i
	}
	close(jobs)
	wg.Wait()
	return apiddiff.Summarize(routes, results), nil
}

// localClient uses no proxy, follows no redirect and asks for no compression.
func localClient(timeout time.Duration) *http.Client {
	return &http.Client{Timeout: timeout, Transport: &http.Transport{DisableCompression: true}, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
}

func fetch(ctx context.Context, client *http.Client, base string, c requestCase) apiddiff.Response {
	q := url.Values{}
	for k, v := range c.Query {
		q.Set(k, v)
	}
	target := base + (&url.URL{Path: c.Path, RawQuery: q.Encode()}).RequestURI()
	var content io.Reader
	if c.payload != nil {
		content = bytes.NewReader(c.payload)
	}
	req, err := http.NewRequestWithContext(ctx, c.Method, target, content)
	if err != nil {
		return apiddiff.Response{Error: "request"}
	}
	for k, v := range c.Headers {
		req.Header.Set(k, v)
	}
	if c.media != "" {
		req.Header.Set("Content-Type", c.media)
	}
	// Compare uncompressed representations on both servers.
	req.Header.Del("Accept-Encoding")
	start := time.Now()
	resp, err := client.Do(req)
	if err != nil {
		return apiddiff.Response{Error: failure(err)}
	}
	const limit = 8 << 20
	body, err := io.ReadAll(io.LimitReader(resp.Body, limit+1))
	elapsed := time.Since(start).Microseconds()
	err = errors.Join(err, resp.Body.Close())
	r := apiddiff.Response{Status: resp.StatusCode, Micros: elapsed, Body: body}
	r.CacheControl = strings.Join(resp.Header.Values("Cache-Control"), ", ")
	if err != nil {
		r.Error = failure(err)
		return r
	}
	if len(body) > limit {
		r.Error = "body_too_large"
		return r
	}
	if ct := resp.Header.Get("Content-Type"); ct != "" {
		r.Media, _, err = mime.ParseMediaType(ct)
		if err != nil {
			r.Error = "invalid_media_type"
		}
	}
	return r
}

func failure(err error) string {
	if errors.Is(err, context.DeadlineExceeded) {
		return "timeout"
	}
	return "transport"
}

func writeReport(out io.Writer, file string, r apiddiff.Report) error {
	if file != "" {
		data, err := json.MarshalIndent(r, "", "  ")
		if err != nil {
			return err
		}
		if err = os.WriteFile(file, append(data, '\n'), 0600); err != nil {
			return err
		}
	}
	w := tabwriter.NewWriter(out, 0, 4, 2, ' ', 0)
	if _, err := fmt.Fprintln(w, "UNIT\tMETHOD\tPATH\tCASES\tFAILED\tSTATE\tGO-PY p50/p95/p99 (us)"); err != nil {
		return err
	}
	for _, s := range r.Routes {
		if _, err := fmt.Fprintf(w, "%s\t%s\t%s\t%d\t%d\t%s\t%v\n", s.Unit, s.Method, s.Path, s.Cases, s.Failed, s.State, s.Delta); err != nil {
			return err
		}
	}
	if err := w.Flush(); err != nil {
		return err
	}
	return writeVerdicts(out, r)
}

// writeVerdicts prints the oracle gate's verdict on each route that has cases.
func writeVerdicts(out io.Writer, r apiddiff.Report) error {
	for _, s := range r.Routes {
		if s.Oracle == nil || s.Cases == 0 {
			continue
		}
		verdict := "oracle_green"
		if !s.Oracle.Green {
			verdict = "oracle_green REFUSED"
		}
		if s.Oracle.Exemption != "" {
			verdict += " (exempted: " + s.Oracle.Exemption + ")"
		}
		if _, err := fmt.Fprintf(out, "%s %s: %s\n", s.Method, s.Path, verdict); err != nil {
			return err
		}
		for _, reason := range s.Oracle.Refusals {
			if _, err := fmt.Fprintf(out, "  - %s\n", reason); err != nil {
				return err
			}
		}
	}
	return nil
}

func coverage(routes []apiddiff.Route, cases []requestCase) apiddiff.Report {
	r := apiddiff.Summarize(routes, nil)
	for _, c := range cases {
		s := &r.Routes[c.route]
		if s.Cases == 0 {
			r.Uncovered--
		}
		s.State = "covered"
		s.Cases++
	}
	return r
}
