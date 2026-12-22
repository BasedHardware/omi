package main

import (
	jsonv2 "encoding/json/v2"
	"errors"
	"io"
	"os"
	"path/filepath"

	"github.com/BasedHardware/omi/backend-go/internal/batchcompare"
)

func runFinal(cfg config, stderr io.Writer) int {
	python, err := readFinal(cfg.python)
	if err != nil {
		return setupError(stderr, "could not read Python final state")
	}
	goState, err := readFinal(cfg.goInput)
	if err != nil || goState.ImplSHA != cfg.commit {
		return setupError(stderr, "could not read Go final state for the requested commit")
	}
	compare := batchcompare.CompareFinal
	if cfg.requireBudget {
		compare = batchcompare.CompareFinalWithFirestore
	}
	report := compare(python, goState)
	if report.InputError {
		return setupError(stderr, "incompatible final states")
	}
	if err := writeReport(cfg.output, report); err != nil {
		return setupError(stderr, "could not create a new report outside Git worktrees")
	}
	if report.GateCount > 0 {
		return 1
	}
	return 0
}

func readFinal(path string) (state batchcompare.FinalState, err error) {
	file, err := os.Open(filepath.Clean(path))
	if err != nil {
		return state, err
	}
	defer func() { err = errors.Join(err, file.Close()) }()
	limited := &io.LimitedReader{R: file, N: maxInputBytes + 1}
	err = jsonv2.UnmarshalRead(limited, &state, jsonv2.RejectUnknownMembers(true))
	if limited.N == 0 {
		return state, errors.New("final state too large")
	}
	return state, err
}
