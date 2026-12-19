package main

import (
	"context"
	"encoding/hex"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"log/slog"
	"os"
	"os/signal"
	"syscall"
)

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	status := run(ctx, os.Args[1:], os.Stdout, os.Stderr)
	stop()
	os.Exit(status)
}

func run(_ context.Context, args []string, stdout, stderr io.Writer) int {
	flags := flag.NewFlagSet("replay", flag.ContinueOnError)
	flags.SetOutput(stderr)
	flags.Usage = func() { flags.PrintDefaults() }
	corpus := flags.String("corpus", "", "JSON corpus file")
	output := flags.String("output", "", "new JSON report file (created with mode 0600)")
	backend := flags.String("backend", "", "Python backend directory (detected from the working directory or corpus if omitted)")
	observations := flags.String("observations", "", "paired observation file to compare")
	commit := flags.String("commit", "", "40-character source commit SHA recorded with the unexplained-difference count")
	testKey := flags.String("test-key-file", "", "optional private replay key file")
	if err := flags.Parse(args); errors.Is(err, flag.ErrHelp) {
		return 0
	} else if err != nil {
		return 2
	}
	if *corpus == "" || *output == "" || *observations == "" || len(*commit) != 40 || flags.NArg() != 0 {
		flags.Usage()
		return 2
	}
	if _, err := hex.DecodeString(*commit); err != nil {
		return failure(stderr, fmt.Errorf("invalid source commit SHA: %w", err))
	}
	input, err := prepareReplay(*backend, *corpus, *output, *testKey, false)
	if err != nil {
		return failure(stderr, err)
	}
	private := *testKey != ""
	if private {
		if _, keyErr := readOwnerTestKey(*testKey); keyErr != nil {
			return failure(stderr, keyErr)
		}
	}
	raw, err := loadObservationFile(*observations, private)
	if err != nil {
		return failure(stderr, err)
	}
	digest := corpusSHA256(input.corpus)
	result, err := compareImportedObservations(raw, input.corpus, *commit, digest, private)
	if err != nil {
		reportErr := writeReport(input.reportPath, invalidObservationReport(*commit, digest, err))
		return failure(stderr, errors.Join(err, reportErr))
	}
	if err := writeReport(input.reportPath, result); err != nil {
		return failure(stderr, err)
	}
	if err := summarize(stdout, result); err != nil {
		return failure(stderr, err)
	}
	if result.Failed > 0 {
		return 2
	}
	if result.Unexplained > 0 {
		return 1
	}
	return 0
}

func stripReportValues(result *report) {
	for index := range result.Cases {
		result.Cases[index].Python = nil
		result.Cases[index].Go = nil
		result.Cases[index].GoEvidence = nil
	}
}

func failure(stderr io.Writer, err error) int {
	slog.New(slog.NewTextHandler(stderr, nil)).Error(err.Error())
	return 2
}

func summarize(stdout io.Writer, result report) error {
	var pythonTokens, goTokens, pythonFirestore, goFirestore int64
	var pythonFailedCommits, goFailedCommits int64
	for _, replayCase := range result.Cases {
		pythonTokens += replayCase.Cost.Python.LLMTokens.Total + replayCase.Cost.Python.EmbeddingTokens
		goTokens += replayCase.Cost.Go.LLMTokens.Total + replayCase.Cost.Go.EmbeddingTokens
		pythonFirestore += replayCase.Cost.Python.Firestore.Total()
		goFirestore += replayCase.Cost.Go.Firestore.Total()
		pythonFailedCommits += replayCase.Cost.Python.Firestore.FailedCommitRPCs
		goFailedCommits += replayCase.Cost.Go.Firestore.FailedCommitRPCs
	}
	_, err := fmt.Fprintf(stdout, "Replay: %d cases, %d matched, %d unexplained differences, %d allowed differences, %d execution errors; tokens Python=%d Go=%d; Firestore ops Python=%d Go=%d; failed Firestore Commit RPCs Python=%d Go=%d\n",
		len(result.Cases), result.Matched, result.Unexplained, result.Expected, result.Failed,
		pythonTokens, goTokens, pythonFirestore, goFirestore, pythonFailedCommits, goFailedCommits)
	return err
}

func writeReport(path string, result report) (err error) {
	f, err := os.OpenFile(path, os.O_CREATE|os.O_WRONLY|os.O_EXCL, 0o600)
	if err != nil {
		return fmt.Errorf("create replay report: %w", err)
	}
	defer func() { err = errors.Join(err, f.Close()) }()
	encoder := json.NewEncoder(f)
	encoder.SetIndent("", "  ")
	return encoder.Encode(result)
}
