package main

import (
	"encoding/json"
	"errors"
	"os"
	"path/filepath"

	"github.com/BasedHardware/omi/backend-go/internal/batchcompare"
)

var errGitOutput = errors.New("report directory is within a Git worktree")

func writeReport(path string, report batchcompare.Report) error {
	dir, err := reportDirectory(path)
	if err != nil {
		return err
	}
	data, err := json.MarshalIndent(report, "", "  ")
	if err != nil {
		return err
	}
	return publishReport(dir, filepath.Base(path), append(data, '\n'))
}

// Resolve ancestor symlinks before checking for Git worktree markers.
func reportDirectory(path string) (string, error) {
	absolute, err := filepath.Abs(path)
	if err != nil {
		return "", err
	}
	dir, err := filepath.EvalSymlinks(filepath.Dir(absolute))
	if err != nil {
		return "", err
	}
	for current := dir; ; current = filepath.Dir(current) {
		if _, err := os.Lstat(filepath.Join(current, ".git")); !errors.Is(err, os.ErrNotExist) {
			if err != nil {
				return "", err
			}
			return "", errGitOutput
		}
		if filepath.Dir(current) == current {
			return dir, nil
		}
	}
}

// A hard link publishes the complete secured file atomically and fails if
// any directory entry already occupies the requested name.
func publishReport(dir, name string, data []byte) (err error) {
	file, err := os.CreateTemp(dir, ".batchcompare-*")
	if err != nil {
		return err
	}
	defer func() { err = errors.Join(err, os.Remove(file.Name())) }()
	if err := completeReport(file, data); err != nil {
		return err
	}
	return os.Link(file.Name(), filepath.Join(dir, name))
}

func completeReport(file *os.File, data []byte) (err error) {
	defer func() { err = errors.Join(err, file.Close()) }()
	if err := file.Chmod(0o600); err != nil {
		return err
	}
	if _, err := file.Write(data); err != nil {
		return err
	}
	return file.Sync()
}
