package main

import (
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"maps"
	"net"
	"net/http"
	"net/url"
	"os"
	"regexp"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/apiddiff"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// sharedConfig is the opt-in shared-state mode: what it may reset and how the servers started.
type sharedConfig struct {
	enabled                                          bool
	emulator, proxy, project, redis, serverEnv, base string
	ignore                                           string
	settle, wait                                     time.Duration

	oracle     bool
	minCases   int
	exemptions string
}

func (s *sharedConfig) register(f *flag.FlagSet) {
	f.BoolVar(&s.enabled, "shared-state", false, "seed state before each request, allow mutations and compare what they stored")
	f.StringVar(&s.emulator, "firestore-emulator", "", "shared state: loopback host:port of a disposable Firestore emulator")
	f.StringVar(&s.proxy, "firestore-proxy", "", "shared state: loopback host:port to listen on; both servers use it as FIRESTORE_EMULATOR_HOST")
	f.StringVar(&s.project, "firestore-project", "", "shared state: demo-* project, erased before every request")
	f.StringVar(&s.redis, "redis", "", "shared state: loopback host:port of an empty Redis, erased before every request (password in REDIS_DB_PASSWORD)")
	f.StringVar(&s.serverEnv, "server-env", "", "shared state: JSON object of the variables both servers were started with")
	f.StringVar(&s.base, "baseline", "", "shared state: JSON documents stored before the servers start and under every case")
	f.StringVar(&s.ignore, "ignore-documents", "", "shared state: comma-separated document patterns that background jobs write, never users or account_deletions")
	f.DurationVar(&s.settle, "settle", 250*time.Millisecond, "shared state: quiet time that ends a request's Firestore work")
	f.DurationVar(&s.wait, "wait-servers", 2*time.Minute, "shared state: how long to wait for both servers to listen")
	f.BoolVar(&s.oracle, "oracle-gate", false, "shared state: fail unless every route with cases earns oracle_green (needs --redis)")
	f.IntVar(&s.minCases, "min-cases", apiddiff.MinOracleCases, "oracle gate: fewest cases per route, never below the default")
	f.StringVar(&s.exemptions, "gate-exemptions", "", "oracle gate: JSON routes with relaxed case rules, each with a reason")
}

// check refuses flags that the chosen mode would ignore.
func (s *sharedConfig) check(f *flag.FlagSet) error {
	shared := []string{"firestore-emulator", "firestore-proxy", "firestore-project", "redis", "server-env", "baseline", "ignore-documents", "settle", "wait-servers", "oracle-gate", "min-cases", "gate-exemptions"}
	readOnly := []string{"concurrency", "require-coverage", "coverage-only"}
	var bad []string
	f.Visit(func(set *flag.Flag) {
		if s.enabled && slices.Contains(readOnly, set.Name) || !s.enabled && slices.Contains(shared, set.Name) {
			bad = append(bad, "--"+set.Name)
		}
	})
	if len(bad) > 0 {
		return fmt.Errorf("%s cannot be used with --shared-state=%t", strings.Join(bad, ", "), s.enabled)
	}
	if !s.enabled {
		return nil
	}
	if !projectName.MatchString(s.project) || s.settle <= 0 || s.wait <= 0 {
		return errors.New("--shared-state needs a demo-* --firestore-project and positive waits")
	}
	for _, pattern := range s.ignored() {
		if collection, _, _ := strings.Cut(pattern, "/"); !apiddiff.ValidDocument(pattern) || slices.Contains([]string{"*", "users", "account_deletions"}, collection) {
			return fmt.Errorf("--ignore-documents cannot name %q", pattern)
		}
	}
	addresses := []string{s.emulator, s.proxy}
	if s.redis != "" {
		addresses = append(addresses, s.redis)
	}
	for _, address := range addresses {
		if _, err := localAddress(address); err != nil {
			return err
		}
	}
	return s.checkGate()
}

func (s *sharedConfig) checkGate() error {
	if !s.oracle && (s.minCases != apiddiff.MinOracleCases || s.exemptions != "") {
		return errors.New("--min-cases and --gate-exemptions need --oracle-gate")
	}
	if s.oracle && s.redis == "" {
		return errors.New("--oracle-gate needs --redis, or a write there would go unseen")
	}
	return nil
}

func (s *sharedConfig) ignored() []string {
	if s.ignore == "" {
		return nil
	}
	return strings.Split(s.ignore, ",")
}

var projectName = regexp.MustCompile(`^demo-[a-z0-9-]+$`)

// localAddress normalizes a loopback host:port.
func localAddress(raw string) (string, error) {
	base, err := localBase("http://" + raw)
	if err != nil {
		return "", fmt.Errorf("address %q: %w", raw, err)
	}
	address := strings.TrimPrefix(base, "http://")
	if _, _, err = net.SplitHostPort(address); err != nil {
		return "", fmt.Errorf("address %q needs a port", raw)
	}
	return address, nil
}

// sharedCase is a request with the state it starts from and what must follow.
type sharedCase struct {
	requestCase
	Body  *apiddiff.Payload `json:"body"`
	State *apiddiff.State   `json:"state"`
	apiddiff.Expectation

	seed apiddiff.Documents
}

var sharedMethods = []string{http.MethodGet, http.MethodHead, http.MethodPost, http.MethodPut, http.MethodPatch, http.MethodDelete}

func prepare(routes []apiddiff.Route, data []byte, base apiddiff.Documents, env map[string]string, redis bool) ([]sharedCase, error) {
	cases, err := parseCases[sharedCase](data)
	if err != nil {
		return nil, err
	}
	requests := make([]requestCase, len(cases))
	owners := map[string]int{}
	for i := range cases {
		c := &cases[i]
		if err = c.prepare(base, env, redis); err != nil {
			return nil, fmt.Errorf("case %d: %w", i+1, err)
		}
		if first := owners[c.State.Owner]; first != 0 {
			return nil, fmt.Errorf("case %d: shares its owner with case %d, whose state a server may have cached", i+1, first)
		}
		owners[c.State.Owner] = i + 1
		requests[i] = c.requestCase
	}
	if err = match(routes, requests, sharedMethods, func(r apiddiff.Route) bool { return r.Mountable }); err != nil {
		return nil, err
	}
	for i := range cases {
		cases[i].route = requests[i].route
	}
	return cases, nil
}

func (c *sharedCase) prepare(base apiddiff.Documents, env map[string]string, redis bool) error {
	if c.State == nil {
		return errors.New("shared-state cases need a state")
	}
	if c.PythonStatus < 100 || c.PythonStatus > 599 {
		return errors.New("python_status must name the status Python answers")
	}
	if !redis && len(c.State.Redis)+len(c.State.RedisObserve) > 0 {
		return errors.New("redis state needs --redis")
	}
	if c.State.AfterAdmission && len(c.Atomic) > 0 {
		return errors.New("after_admission allows no writes, so atomic does not apply")
	}
	for _, path := range c.Atomic {
		if !apiddiff.ValidDocument(path) {
			return fmt.Errorf("atomic %q is not a document path", path)
		}
	}
	if err := c.encode(); err != nil {
		return err
	}
	var err error
	c.seed, err = c.State.Seed(base, env)
	return err
}

func (c *sharedCase) encode() (err error) {
	if c.Body == nil {
		return nil
	}
	if c.Method == http.MethodGet || c.Method == http.MethodHead {
		return errors.New("a read takes no body")
	}
	for name := range c.Headers {
		if http.CanonicalHeaderKey(name) == "Content-Type" {
			return errors.New("the body sets Content-Type")
		}
	}
	c.media, c.payload, err = c.Body.Encode()
	return err
}

func readJSON(file string, out any) error {
	if file == "" {
		return nil
	}
	data, err := load(file, nil)
	if err != nil {
		return err
	}
	if err = json.Unmarshal(data, out); err != nil {
		return fmt.Errorf("%s: %w", file, err)
	}
	return nil
}

func executeShared(ctx context.Context, c config, routes []apiddiff.Route, data []byte) (report apiddiff.Report, err error) {
	var env map[string]string
	var base apiddiff.Documents
	if err = errors.Join(readJSON(c.shared.serverEnv, &env), readJSON(c.shared.base, &base)); err != nil {
		return report, err
	}
	cases, err := prepare(routes, data, base, env, c.shared.redis != "")
	if err != nil {
		return report, err
	}
	var gate apiddiff.Gate
	if c.shared.oracle {
		if gate, err = c.shared.gate(routes); err != nil {
			return report, err
		}
	}
	r := runner{allRedis: c.shared.oracle, timeout: c.timeout, quiet: c.shared.settle, client: localClient(c.timeout)}
	defer r.client.CloseIdleConnections()
	if r.python, err = localBase(c.python); err != nil {
		return report, fmt.Errorf("python-base: %w", err)
	}
	if r.goBase, err = localBase(c.goBase); err != nil {
		return report, fmt.Errorf("go-base: %w", err)
	}
	closeStores, err := r.open(ctx, c.shared, base)
	if err != nil {
		return report, err
	}
	defer func() { err = errors.Join(err, closeStores()) }()
	for _, origin := range []string{r.python, r.goBase} {
		if err = waitListening(ctx, origin, c.shared.wait); err != nil {
			return report, err
		}
	}
	results := make([]apiddiff.Result, len(cases))
	for i, item := range cases {
		if results[i], err = r.compare(ctx, item); err != nil {
			return report, fmt.Errorf("case %d: %w", i+1, err)
		}
		results[i].Case, results[i].RouteIndex = i+1, item.route
	}
	report = apiddiff.Summarize(routes, results)
	if c.shared.oracle {
		report.Refused = !gate.Judge(&report)
	}
	return report, nil
}

func (s *sharedConfig) gate(routes []apiddiff.Route) (apiddiff.Gate, error) {
	var exemptions []apiddiff.Exemption
	if s.exemptions != "" {
		data, err := load(s.exemptions, nil)
		if err == nil {
			exemptions, err = parseCases[apiddiff.Exemption](data)
		}
		if err != nil {
			return apiddiff.Gate{}, fmt.Errorf("%s: %w", s.exemptions, err)
		}
	}
	return apiddiff.NewGate(s.minCases, routes, exemptions)
}

// open seeds the baseline and only then starts the proxy, so a server that reads a global
// document at startup finds it.
func (r *runner) open(ctx context.Context, c sharedConfig, base apiddiff.Documents) (func() error, error) {
	emulator, err := localAddress(c.emulator)
	if err != nil {
		return nil, err
	}
	listen, err := localAddress(c.proxy)
	if err != nil {
		return nil, err
	}
	r.stores = stores{client: localClient(30 * time.Second), base: "http://" + emulator, project: c.project, ignored: c.ignored()}
	closers := []func() error{}
	closeAll := func() error {
		var failed error
		for _, next := range slices.Backward(closers) {
			failed = errors.Join(failed, next())
		}
		return failed
	}
	if c.redis != "" {
		if r.stores.redis, err = openRedis(ctx, c.redis); err != nil {
			return nil, err
		}
		closers = append(closers, r.stores.redis.Close)
	}
	// The ignored documents count here: nothing that exists may be erased.
	found, err := stores{client: r.stores.client, base: r.stores.base, project: c.project}.snapshot(ctx, nil, false)
	if err == nil && len(found.Firestore) > 0 {
		err = errors.New("refusing to erase a Firestore project that is not empty")
	}
	if err == nil {
		err = r.stores.reset(ctx, base, nil)
	}
	if err != nil {
		return nil, errors.Join(err, closeAll())
	}
	if r.proxy, err = startProxy(ctx, listen, emulator); err != nil {
		return nil, errors.Join(err, closeAll())
	}
	closers = append(closers, r.proxy.Close)
	return closeAll, nil
}

func openRedis(ctx context.Context, raw string) (*redisx.Client, error) {
	address, err := localAddress(raw)
	if err != nil {
		return nil, err
	}
	client, err := redisx.New(redisx.Config{Addr: address, Username: "default", Password: os.Getenv("REDIS_DB_PASSWORD")})
	if err != nil {
		return nil, err
	}
	size, err := client.Do(ctx, "DBSIZE")
	if err == nil && size.Int != 0 {
		err = errors.New("refusing to erase a Redis database that is not empty")
	}
	if err != nil {
		return nil, errors.Join(err, client.Close())
	}
	return client, nil
}

func waitListening(ctx context.Context, origin string, limit time.Duration) error {
	u, err := url.Parse(origin)
	if err != nil {
		return err
	}
	address := u.Host
	if u.Port() == "" {
		address = net.JoinHostPort(u.Hostname(), map[string]string{"http": "80", "https": "443"}[u.Scheme])
	}
	ctx, cancel := context.WithTimeout(ctx, limit)
	defer cancel()
	for {
		conn, err := new(net.Dialer).DialContext(ctx, "tcp", address)
		if err == nil {
			return conn.Close()
		}
		select {
		case <-ctx.Done():
			return fmt.Errorf("%s is not listening: %w", origin, err)
		case <-time.After(100 * time.Millisecond):
		}
	}
}

// runner sends one request at a time, because the two servers share their stores.
type runner struct {
	python, goBase string
	client         *http.Client
	stores         stores
	proxy          *proxy
	timeout, quiet time.Duration
	// allRedis compares every key a request leaves in Redis, not only the observed ones.
	allRedis bool
}

// observe runs a case once from its seed. before is the state the request found.
func (r *runner) observe(ctx context.Context, base string, c sharedCase, p plan) (before apiddiff.Snapshot, o apiddiff.Observation, err error) {
	if err = r.stores.reset(ctx, c.seed, c.State.Redis); err != nil {
		return before, o, err
	}
	// Go alone is judged once the deletion marker lands, and admission may count a request.
	allRedis := r.allRedis && !c.State.AfterAdmission
	if before, err = r.stores.snapshot(ctx, c.State.RedisObserve, allRedis); err != nil {
		return before, o, err
	}
	p.atomic = c.Atomic
	r.proxy.arm(p)
	o.Window.From = time.Now()
	o.Response = fetch(ctx, r.client, base, c.requestCase)
	if err = r.proxy.settle(ctx, r.quiet); err != nil {
		return before, o, err
	}
	o.Window.To = time.Now()
	if o.Commits, o.Landed, err = r.proxy.record(); err != nil {
		return before, o, fmt.Errorf("storing the deletion marker: %w", err)
	}
	o.State, err = r.stores.snapshot(ctx, c.State.RedisObserve, allRedis)
	return before, o, err
}

func (r *runner) compare(ctx context.Context, c sharedCase) (apiddiff.Result, error) {
	var result apiddiff.Result
	var p plan
	if c.State.AfterAdmission {
		marker := apiddiff.Documents{c.State.MarkerPath(): apiddiff.DeletionMarker()}
		p.marker = c.State.MarkerPath()
		p.land = func(ctx context.Context) error { return r.stores.write(ctx, marker) }
	}
	_, python, err := r.observe(ctx, r.python, c, p)
	if err != nil {
		return result, fmt.Errorf("python: %w", err)
	}
	before, goSide, err := r.observe(ctx, r.goBase, c, p)
	if err != nil {
		return result, fmt.Errorf("go: %w", err)
	}
	if c.State.AfterAdmission {
		before.Firestore = maps.Clone(before.Firestore)
		before.Firestore[c.State.MarkerPath()] = map[string]any{"fields": apiddiff.DeletionMarker().Fields}
		result.Differences = c.CheckDeletion(before, python, goSide)
	} else {
		result.Differences = c.CompareShared(python, goSide)
	}
	for _, contention := range []bool{false, true} {
		for n := 1; n <= goSide.Commits; n++ {
			was, got, err := r.observe(ctx, r.goBase, c, plan{failFrom: n, contention: contention})
			if err != nil {
				return result, fmt.Errorf("go with commit %d failing: %w", n, err)
			}
			name := fmt.Sprintf("atomic/%s/%d", map[bool]string{false: "precondition", true: "contention"}[contention], n)
			result.Differences = append(result.Differences, c.CheckFault(name, was, goSide, got)...)
		}
	}
	python.Response.Body, goSide.Response.Body = nil, nil
	result.Python, result.Go = python.Response, goSide.Response
	return result, nil
}
