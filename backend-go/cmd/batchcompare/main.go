// Command batchcompare compares Python and Go batch decision JSONL streams.
package main

import (
	"bufio"
	"encoding/hex"
	"errors"
	"flag"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/batchcompare"
	"github.com/BasedHardware/omi/backend-go/internal/batchcompare/registry"
)

func main() {
	os.Exit(run(os.Args[1:], os.Stderr))
}

type config struct {
	python, goInput, output, commit, pythonCommit string
	whatIf, final, requireBudget, rollout         bool
}

func parseArgs(args []string) (config, bool) {
	var cfg config
	flags := flag.NewFlagSet("batchcompare", flag.ContinueOnError)
	flags.SetOutput(io.Discard)
	flags.StringVar(&cfg.python, "python", "", "Python decision JSONL")
	flags.StringVar(&cfg.goInput, "go", "", "Go decision JSONL")
	flags.StringVar(&cfg.output, "output", "", "new report JSON file")
	flags.StringVar(&cfg.commit, "commit", "", "full Go implementation commit")
	flags.StringVar(&cfg.pythonCommit, "python-commit", "", "full Python implementation commit for rollout evidence")
	flags.BoolVar(&cfg.whatIf, "what-if", false, "evaluate proposed divergence rules")
	flags.BoolVar(&cfg.final, "final", false, "compare quiet JSON snapshots instead of decisions")
	flags.BoolVar(&cfg.requireBudget, "require-firestore-budget", false, "require paired Firestore counters in quiet snapshots")
	flags.BoolVar(&cfg.rollout, "rollout", false, "reconcile matched Batch rollout receipts")
	err := flags.Parse(args)
	return cfg, err == nil && flags.NArg() == 0 && cfg.python != "" && cfg.goInput != "" &&
		cfg.output != "" && validCommit(cfg.commit) && (!cfg.requireBudget || cfg.final) &&
		(!cfg.rollout || !cfg.final && !cfg.whatIf && validCommit(cfg.pythonCommit))
}

func validCommit(commit string) bool {
	_, err := hex.DecodeString(commit)
	return len(commit) == 40 && err == nil && strings.ToLower(commit) == commit
}

func run(args []string, stderr io.Writer) int {
	cfg, ok := parseArgs(args)
	if !ok {
		return setupError(stderr, "usage: batchcompare -python a.jsonl -go b.jsonl -output report.json -commit <go-40hex> [-what-if] [-final [-require-firestore-budget] | -rollout -python-commit <python-40hex>]")
	}
	if cfg.rollout {
		return runRollout(cfg, stderr)
	}
	if cfg.final {
		return runFinal(cfg, stderr)
	}
	python, err := readStream(cfg.python, "python", "")
	if err != nil {
		return setupError(stderr, "could not read valid Python decision records")
	}
	goRecords, err := readStream(cfg.goInput, "go", cfg.commit)
	if err != nil {
		return setupError(stderr, "could not read valid Go decision records for the requested commit")
	}
	if len(python) == 0 && len(goRecords) == 0 {
		return setupError(stderr, "both decision streams are empty")
	}
	rules, err := registry.Load(registry.ProposedRules(), cfg.whatIf)
	if err != nil {
		return setupError(stderr, "could not load the batch comparison registry")
	}
	report := batchcompare.Compare(python, goRecords, rules)
	if report.InputError {
		return setupError(stderr, "incompatible decision streams")
	}
	if err := writeReport(cfg.output, report); err != nil {
		return setupError(stderr, "could not create a new report outside Git worktrees")
	}
	if report.GateCount > 0 {
		return 1
	}
	return 0
}

func setupError(stderr io.Writer, message string) int {
	if _, err := fmt.Fprintln(stderr, message); err != nil {
		return 2
	}
	return 2
}

// The replay driver caps a candidate response at 32 MiB. Bound each
// input as a whole, including streams of individually small records.
const maxInputBytes = 32 << 20

func readStream(path, side, commit string) (records []batchcompare.Record, err error) {
	file, err := os.Open(filepath.Clean(path))
	if err != nil {
		return nil, err
	}
	defer func() { err = errors.Join(err, file.Close()) }()
	return scanStream(file, side, commit)
}

func scanStream(stream io.Reader, side, commit string) ([]batchcompare.Record, error) {
	limited := &io.LimitedReader{R: stream, N: maxInputBytes + 1}
	scanner := bufio.NewScanner(limited)
	scanner.Buffer(make([]byte, 64<<10), 4<<20)
	var records []batchcompare.Record
	for scanner.Scan() {
		record, err := batchcompare.Decode(scanner.Bytes())
		if err != nil || record.Envelope.Side != side || (commit != "" && record.Envelope.ImplSHA != commit) {
			return nil, batchcompare.ErrInvalidRecord
		}
		records = append(records, record)
	}
	if limited.N == 0 {
		return nil, errors.New("decision stream too large")
	}
	return records, scanner.Err()
}
