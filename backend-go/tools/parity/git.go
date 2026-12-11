package main

import (
	"bytes"
	"context"
	"fmt"
	"os/exec"
	"strings"
)

// git runs one read-only git command in the repository and returns its standard output.
func (t tree) git(ctx context.Context, args ...string) (string, error) {
	cmd := exec.CommandContext(ctx, "git", append([]string{"-C", t.root}, args...)...)
	var out, errOut bytes.Buffer
	cmd.Stdout, cmd.Stderr = &out, &errOut
	if err := cmd.Run(); err != nil {
		return "", fmt.Errorf("git %s: %w: %s", strings.Join(args, " "), err, strings.TrimSpace(errOut.String()))
	}
	return out.String(), nil
}

func lines(text string) []string {
	var out []string
	for line := range strings.SplitSeq(text, "\n") {
		if line != "" {
			out = append(out, line)
		}
	}
	return out
}

// integrationBase is the commit a lane's work is measured from: the merge base with the
// integration branch when it exists, otherwise with main.
func (t tree) integrationBase(ctx context.Context) (string, string, error) {
	for _, ref := range []string{"origin/go-port/integration", "origin/main"} {
		if _, err := t.git(ctx, "rev-parse", "--verify", "--quiet", ref+"^{commit}"); err != nil {
			continue
		}
		base, err := t.git(ctx, "merge-base", "HEAD", ref)
		if err != nil {
			return "", "", err
		}
		return strings.TrimSpace(base), ref, nil
	}
	return "", "", fmt.Errorf("neither origin/go-port/integration nor origin/main is a known ref")
}

// workingChanges lists every path that differs from base in the working tree, tracked or not.
func (t tree) workingChanges(ctx context.Context, base string) ([]string, error) {
	diff, err := t.git(ctx, "diff", "--name-only", "--no-renames", base)
	if err != nil {
		return nil, err
	}
	untracked, err := t.git(ctx, "ls-files", "--others", "--exclude-standard")
	if err != nil {
		return nil, err
	}
	return append(lines(diff), lines(untracked)...), nil
}
