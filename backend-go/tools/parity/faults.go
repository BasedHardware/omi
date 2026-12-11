package main

import (
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"math/rand/v2"
	"os"
	"path/filepath"
	"sort"
	"strings"
)

const faultSchema = "parity-fault/v1"

// savedFault is one schedule that once broke a unit, kept under
// parity/faults/<unit>/failing/ and replayed on every later run.
type savedFault struct {
	Schema string `json:"schema"`
	Unit   string `json:"unit"`
	Case   string `json:"case"`
	Fault  fault  `json:"fault"`
	// Pointer and Kind are the first difference seen when it was saved.
	Pointer string `json:"pointer"`
	Kind    string `json:"kind"`
}

func (f fault) String() string { return fmt.Sprintf("%s#%d %s", f.Port, f.Nth, f.Fault) }

func faultFile(caseID string, f fault) string {
	port := strings.NewReplacer("/", "_", " ", "_").Replace(f.Port)
	return fmt.Sprintf("%s--%s-%d-%s.json", caseID, port, f.Nth, f.Fault)
}

// schedules lists one crash and one transient fault for every call a clean run made, in a
// seeded order. calls maps a port to how many times the case called it.
func schedules(calls map[string]int, seed uint64) []fault {
	ports := make([]string, 0, len(calls))
	for port := range calls {
		ports = append(ports, port)
	}
	sort.Strings(ports)
	var all []fault
	for _, port := range ports {
		for nth := 1; nth <= calls[port]; nth++ {
			all = append(all, fault{Port: port, Nth: nth, Fault: "crash"}, fault{Port: port, Nth: nth, Fault: "transient"})
		}
	}
	rng := rand.New(rand.NewPCG(seed, 0x9e3779b97f4a7c15))
	rng.Shuffle(len(all), func(i, j int) { all[i], all[j] = all[j], all[i] })
	return all
}

func faultsDir(t tree, unit string) string { return t.goPath("parity/faults/" + unit + "/failing") }

// loadSaved reads the unit's failing schedules; a unit with none has no directory.
func loadSaved(dir string) ([]savedFault, error) {
	names, err := filepath.Glob(filepath.Join(dir, "*.json"))
	if err != nil {
		return nil, err
	}
	sort.Strings(names)
	saved := make([]savedFault, 0, len(names))
	for _, name := range names {
		data, readErr := os.ReadFile(name)
		if readErr != nil {
			return nil, readErr
		}
		var one savedFault
		if decodeErr := json.Unmarshal(data, &one); decodeErr != nil {
			return nil, fmt.Errorf("%s: %w", filepath.Base(name), decodeErr)
		}
		if one.Schema != faultSchema {
			return nil, fmt.Errorf("%s: schema is %q, want %q", filepath.Base(name), one.Schema, faultSchema)
		}
		saved = append(saved, one)
	}
	return saved, nil
}

func saveFault(dir string, one savedFault) error {
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return err
	}
	data, err := json.MarshalIndent(one, "", "  ")
	if err != nil {
		return err
	}
	return os.WriteFile(filepath.Join(dir, faultFile(one.Case, one.Fault)), append(data, '\n'), 0o644)
}

// judgeFault compares what a faulted and redelivered case left behind with the no-fault
// `then`: the same documents and Redis values, and no outbound call made more often. The response is not
// compared, and neither is the order of calls: a redelivery may answer and interleave
// differently and still be correct.
func judgeFault(want, got *outcome) *comparison {
	c := &comparison{}
	c.documents(want.FirestoreAfter, got.FirestoreAfter)
	c.object("/redis_after", want.RedisAfter, got.RedisAfter)
	effects := &comparison{}
	effects.effects(want.Effects, got.Effects)
	for _, d := range effects.differences {
		if d.Kind != kindEffectOrder {
			c.differences = append(c.differences, d)
		}
	}
	c.leaves += effects.leaves
	return c
}

// underFault runs one case with one fault scheduled, redelivers the request if the first
// delivery failed, and returns what was left behind.
func (s *session) underFault(ctx context.Context, one *caseFile, f fault) (*outcome, error) {
	faulted := *one
	faulted.Given.Faults = []fault{f}
	redeliver := func(status int, err error) bool { return err != nil || status >= 500 }
	got, _, err := s.observeWith(ctx, &faulted, redeliver)
	return got, err
}

type faultOptions struct {
	unit string
	seed uint64
	max  int
}

type faultTally struct {
	cases, run, failed, saved, replayed int
	lines                               []string
}

func cmdFaults(ctx context.Context, t tree, args []string, stdout, stderr io.Writer) int {
	var opts faultOptions
	flags := flag.NewFlagSet("faults", flag.ContinueOnError)
	flags.SetOutput(stderr)
	flags.StringVar(&opts.unit, "unit", "", "unit id; it must be marked recoverable in parity/units.json")
	flags.Uint64Var(&opts.seed, "seed", 1, "seed of the schedule order")
	flags.IntVar(&opts.max, "max", 200, "most new schedules to run; saved failing schedules always run")
	if err := flags.Parse(args); err != nil || flags.NArg() != 0 || opts.unit == "" {
		return setupError(stderr, fmt.Errorf("usage: parity faults -unit <id> [-seed N] [-max 200]"))
	}
	reg, err := t.registry()
	if err != nil {
		return setupError(stderr, err)
	}
	u, err := reg.unit(opts.unit)
	if err != nil {
		return setupError(stderr, err)
	}
	if !u.Recoverable {
		return setupError(stderr, fmt.Errorf("unit %s is not marked recoverable in parity/units.json: a fault run applies to units that promise recovery", opts.unit))
	}
	tally, err := runFaults(ctx, t, opts)
	if err != nil {
		return setupError(stderr, err)
	}
	out := &printer{w: stdout}
	for i, line := range tally.lines {
		if i < maxFailureLines {
			out.f("%s\n", line)
		}
	}
	out.f("FAULTS unit=%s seed=%d cases=%d schedules=%d replayed=%d failed=%d saved=%d\n",
		opts.unit, opts.seed, tally.cases, tally.run, tally.replayed, tally.failed, tally.saved)
	if tally.failed > 0 {
		return finish(stderr, out, exitDiff)
	}
	return finish(stderr, out, exitOK)
}

// runFaults replays the unit's saved failing schedules, then one new schedule per port
// call of each case, and saves every schedule that leaves different documents or a repeated
// outbound call behind.
func runFaults(ctx context.Context, t tree, opts faultOptions) (*faultTally, error) {
	corp, err := loadCorpus(t.corpusDir(opts.unit))
	if err != nil {
		return nil, err
	}
	cases := corp.recorded()
	if len(cases) == 0 {
		return nil, fmt.Errorf("unit %s has no recorded case", opts.unit)
	}
	saved, err := loadSaved(faultsDir(t, opts.unit))
	if err != nil {
		return nil, err
	}
	shared, closeBench, err := openBench(ctx, cases)
	if err != nil {
		return nil, err
	}
	sess, stop, err := shared.start(ctx, t, "", "draft")
	if err != nil {
		return nil, joinCleanup(err, closeBench())
	}
	tally, runErr := sess.faultCases(ctx, t, opts, cases, saved)
	return tally, joinCleanup(runErr, stop(), closeBench())
}

func (s *session) faultCases(ctx context.Context, t tree, opts faultOptions, cases []*caseFile, saved []savedFault) (*faultTally, error) {
	tally := &faultTally{cases: len(cases)}
	byID := map[string]*caseFile{}
	for _, one := range cases {
		byID[one.ID] = one
	}
	done := map[string]bool{}
	try := func(one *caseFile, f fault, replay bool) error {
		if done[faultFile(one.ID, f)] {
			return nil
		}
		done[faultFile(one.ID, f)] = true
		got, err := s.underFault(ctx, one, f)
		if err != nil {
			return fmt.Errorf("case %s under %s: %w", one.ID, f, err)
		}
		want, normalized, err := normalize(one.Normalize, one.Then, got, window{})
		if err != nil {
			return err
		}
		tally.run++
		if replay {
			tally.replayed++
		}
		verdict := judgeFault(want, normalized)
		if len(verdict.differences) == 0 {
			return nil
		}
		first := verdict.differences[0]
		tally.failed++
		tally.lines = append(tally.lines, fmt.Sprintf("FAULT FAIL %s rules=%s %s %s %s", one.ID, strings.Join(one.Rules, ","), f, first.Pointer, first.Kind))
		if replay {
			return nil
		}
		tally.saved++
		return saveFault(faultsDir(t, opts.unit), savedFault{
			Schema: faultSchema, Unit: opts.unit, Case: one.ID, Fault: f, Pointer: first.Pointer, Kind: first.Kind,
		})
	}
	for _, old := range saved {
		if one := byID[old.Case]; one != nil {
			if err := try(one, old.Fault, true); err != nil {
				return nil, err
			}
		}
	}
	budget, observed := opts.max, 0
	for _, one := range cases {
		clean := s.run(ctx, one)
		if !clean.Passed {
			return nil, fmt.Errorf("case %s does not pass without a fault: fix `make parity UNIT=%s` first", one.ID, opts.unit)
		}
		observed += len(s.portCalls)
		for _, f := range schedules(s.portCalls, opts.seed) {
			if budget == 0 {
				break
			}
			budget--
			if err := try(one, f, false); err != nil {
				return nil, err
			}
		}
	}
	if observed == 0 {
		return nil, fmt.Errorf("no port call was observed in %d case(s): the unit's stub wiring in cmd/parityd never calls Faults.At, so nothing was tested", len(cases))
	}
	return tally, nil
}
