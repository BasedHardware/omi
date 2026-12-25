package main

import (
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"io/fs"
	"maps"
	"os"
	"path"
	"path/filepath"
	"regexp"
	"slices"
	"strings"
)

func sortedKeys[V any](m map[string]V) []string { return slices.Sorted(maps.Keys(m)) }

var version = regexp.MustCompile(`^v?[0-9]+([.][0-9]+)+([-_][a-zA-Z0-9._-]+)?$`)
var digest = regexp.MustCompile(`^sha256:[a-fA-F0-9]{64}$`)

func pinned(image string) bool {
	ref, hash, hasHash := strings.Cut(image, "@")
	_, tag, _ := strings.Cut(path.Base(ref), ":")
	if strings.EqualFold(tag, "latest") {
		return false
	}
	if hasHash {
		return digest.MatchString(hash)
	}
	return version.MatchString(tag)
}

// Match paths and their ancestors in order. A later negation can reopen
// an excluded directory or just individual files below it.
// Return the winning pattern so a broad parent grant cannot stand in for
// a per-command allowlist entry.
func ignored(file string, rules []string) (excluded bool, pattern string) {
	for _, line := range rules {
		rule := strings.TrimSpace(line)
		if rule == "" || strings.HasPrefix(rule, "#") {
			continue
		}
		rule, include := strings.CutPrefix(rule, "!")
		rule = strings.Trim(path.Clean(rule), "/")
		for current := file; current != "."; current = path.Dir(current) {
			if match(strings.Split(rule, "/"), strings.Split(current, "/")) {
				excluded, pattern = !include, rule
				break
			}
		}
	}
	return excluded, pattern
}

func match(pattern, parts []string) bool {
	for len(pattern) > 0 {
		if pattern[0] == "**" {
			return match(pattern[1:], parts) || len(parts) > 0 && match(pattern, parts[1:])
		}
		if len(parts) == 0 {
			return false
		}
		ok, err := path.Match(pattern[0], parts[0])
		if err != nil || !ok {
			return false
		}
		pattern, parts = pattern[1:], parts[1:]
	}
	return len(parts) == 0
}

var sensitive = regexp.MustCompile(`(?i)(^|[/._-])(env|secrets?|credentials?|id_rsa|private[-_]key|service[-_]?account|netrc|npmrc)([/._-]|$)|\.(pem|p12|key)$`)

func sources(rest string) ([]string, bool, error) {
	stage := false
	for strings.HasPrefix(rest, "--") {
		end := strings.IndexAny(rest, " \t")
		if end < 0 {
			return nil, false, fmt.Errorf("missing COPY operands")
		}
		stage = stage || strings.HasPrefix(rest, "--from=")
		rest = strings.TrimSpace(rest[end:])
	}
	var fields []string
	if strings.HasPrefix(rest, "[") {
		if err := json.Unmarshal([]byte(rest), &fields); err != nil {
			return nil, false, err
		}
	} else {
		fields = strings.Fields(rest)
	}
	if len(fields) < 2 {
		return nil, false, fmt.Errorf("missing COPY destination")
	}
	return fields[:len(fields)-1], stage, nil
}

type image struct {
	check
	commands map[string]check
}

// This tracked routing test vector contains synthetic failure cases. Pin
// its contents so replacing it with credentials still trips the check.
func knownVector(file string) bool {
	if !strings.HasSuffix(file, "internal/gatewaypolicy/testdata/vectors/credentials.json") {
		return false
	}
	b, err := os.ReadFile(file)
	return err == nil && fmt.Sprintf("%x", sha256.Sum256(b)) == "80aa8b35967166c27d8ca1048f59c9f4b42401dacacf51c0af0856b73451c4b8"
}

func (im *image) copySource(src string, stage bool, file string) {
	src = path.Clean(strings.Trim(src, "\"'"))
	if sensitive.MatchString(src) {
		im.fail("sensitive COPY " + src)
		return
	}
	if stage {
		return
	}
	if src == "." || src == "cmd" || src == "backend-go" || strings.ContainsAny(src, "$*?[") || !filepath.IsLocal(src) {
		im.fail("unverifiable broad or dynamic COPY " + src)
		return
	}
	root := "."
	if strings.HasPrefix(src, "backend-go/") || strings.HasPrefix(src, "backend/") {
		root = ".."
	}
	ignore := file + ".dockerignore"
	if _, err := os.Stat(ignore); os.IsNotExist(err) {
		ignore = filepath.Join(root, ".dockerignore")
	}
	data, err := os.ReadFile(ignore)
	if err != nil && !os.IsNotExist(err) {
		im.fail(err.Error())
		return
	}
	rules := strings.Split(string(data), "\n")
	name, isCmd := strings.CutPrefix(strings.TrimPrefix(src, "backend-go/"), "cmd/")
	var finding check
	if isCmd {
		name, _, _ = strings.Cut(name, "/")
		finding = im.commands[name]
	}
	denyAll := slices.ContainsFunc(rules, func(rule string) bool {
		return strings.TrimSpace(rule) == "**"
	})
	err = filepath.WalkDir(filepath.Join(root, src), func(f string, d fs.DirEntry, err error) error {
		if err != nil {
			return err
		}
		if d.IsDir() {
			return nil
		}
		rel := strings.TrimPrefix(f, "../")
		excluded, pattern := ignored(rel, rules)
		if isCmd && strings.HasSuffix(rel, ".go") && !strings.HasSuffix(rel, "_test.go") {
			if excluded {
				return fmt.Errorf("%s excludes %s", ignore, rel)
			}
			if denyAll && pattern != src && !strings.HasPrefix(pattern, src+"/") {
				return fmt.Errorf("%s lacks an explicit allowlist entry for %s", ignore, rel)
			}
		} else if !excluded && !strings.HasSuffix(rel, ".go") && sensitive.MatchString(rel) && !knownVector(f) {
			return fmt.Errorf("sensitive COPY %s", rel)
		}
		return nil
	})
	if err != nil {
		finding.fail(err.Error())
	}
	if isCmd {
		im.commands[name] = finding
	} else {
		im.Failures = append(im.Failures, finding.Failures...)
	}
}

func inspectImage(file string, content string) image {
	im := image{commands: map[string]check{}}
	stages := map[string]bool{}
	user := ""
	seen := false
	content = strings.ReplaceAll(content, "\r\n", "\n")
	for line := range strings.Lines(strings.ReplaceAll(content, "\\\n", " ")) {
		fields := strings.Fields(line)
		if len(fields) == 0 {
			continue
		}
		switch strings.ToUpper(fields[0]) {
		case "FROM":
			seen = true
			user = ""
			args := fields[1:]
			if len(args) > 0 && strings.HasPrefix(args[0], "--platform=") {
				args = args[1:]
			}
			if len(args) == 0 {
				im.fail("missing base image")
				continue
			}
			if !stages[args[0]] && args[0] != "scratch" && !pinned(args[0]) {
				im.fail("unpinned base " + args[0])
			}
			if len(args) == 3 && strings.EqualFold(args[1], "AS") {
				stages[args[2]] = true
			}
		case "USER":
			user = strings.Join(fields[1:], " ")
		case "COPY", "ADD":
			srcs, stage, err := sources(strings.TrimSpace(strings.TrimSpace(line)[len(fields[0]):]))
			if err != nil {
				im.fail(err.Error())
				continue
			}
			for _, src := range srcs {
				im.copySource(src, stage, file)
			}
		}
	}
	if !seen {
		im.fail("missing FROM")
	}
	if user != "65532:65532" && user != "nonroot" {
		im.fail("final USER must be 65532:65532 or nonroot")
	}
	return im
}

func inspectImages() map[string]check {
	results := map[string]check{}
	entries, err := os.ReadDir(".")
	if err != nil {
		return map[string]check{"Dockerfile": {Failures: []string{err.Error()}}}
	}
	for _, entry := range entries {
		file := entry.Name()
		if !strings.HasPrefix(file, "Dockerfile") || strings.HasSuffix(file, ".dockerignore") {
			continue
		}
		data, err := os.ReadFile(file)
		im := inspectImage(file, string(data))
		if err != nil {
			im.fail(err.Error())
		}
		if len(im.commands) == 0 {
			im.fail("no cmd COPY")
			results[file] = im.check
		}
		for name, c := range im.commands {
			result := results[name]
			for _, msg := range slices.Concat(im.Failures, c.Failures) {
				result.fail(file + ": " + msg)
			}
			results[name] = result
		}
	}
	return results
}
