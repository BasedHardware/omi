package main

import (
	jsonv2 "encoding/json/v2"
	"errors"
	"io"
	"os"
	"path/filepath"

	"github.com/BasedHardware/omi/backend-go/internal/batchcompare"
)

func runRollout(cfg config, stderr io.Writer) int {
	python, err := readRollout(cfg.python)
	if err != nil || python.ImplSHA != cfg.pythonCommit {
		return setupError(stderr, "could not read Python rollout evidence for the requested commit")
	}
	goEvidence, err := readRollout(cfg.goInput)
	if err != nil || goEvidence.ImplSHA != cfg.commit {
		return setupError(stderr, "could not read Go rollout evidence for the requested commit")
	}
	report, err := batchcompare.CompareRollout(python, goEvidence)
	if err != nil {
		return setupError(stderr, err.Error())
	}
	output := struct {
		batchcompare.RolloutReport
		PythonImplSHA string `json:"python_impl_sha"`
		GoImplSHA     string `json:"go_impl_sha"`
	}{report, python.ImplSHA, goEvidence.ImplSHA}
	if err := writeReport(cfg.output, output); err != nil {
		return setupError(stderr, "could not create a new report outside Git worktrees")
	}
	if !report.CostQualified || !report.LatencyQualified {
		return 1
	}
	return 0
}

func readRollout(path string) (e batchcompare.RolloutEvidence, err error) {
	file, err := os.Open(filepath.Clean(path))
	if err != nil {
		return e, err
	}
	defer func() { err = errors.Join(err, file.Close()) }()
	limited := &io.LimitedReader{R: file, N: maxInputBytes + 1}
	err = jsonv2.UnmarshalRead(limited, &e, jsonv2.RejectUnknownMembers(true))
	if limited.N == 0 {
		return e, errors.New("rollout evidence too large")
	}
	return e, err
}
