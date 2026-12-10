package main

import (
	"crypto/sha256"
	"encoding/hex"
	"io/fs"
	"os"
	"path/filepath"
	"sort"
	"strings"
)

// fileDigest is the lowercase hex sha256 of a file's bytes.
func fileDigest(path string) (string, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		return "", err
	}
	sum := sha256.Sum256(data)
	return hex.EncodeToString(sum[:]), nil
}

// sourceDigest hashes a python_sources entry: a file's bytes, or for a directory every
// file under it by sorted relative path. A missing path hashes as "missing" so a deleted
// source reads as drift, not as an error.
func sourceDigest(t tree, rel string) (string, error) {
	info, err := os.Stat(t.path(rel))
	if os.IsNotExist(err) {
		return "missing", nil
	}
	if err != nil {
		return "", err
	}
	if !info.IsDir() {
		return fileDigest(t.path(rel))
	}
	files, err := walkFiles(t, rel)
	if err != nil {
		return "", err
	}
	return digestFiles(t, files)
}

// harnessDigest is one digest over every frozen harness file, by sorted path. Two trees
// with the same digest score a unit with the same harness.
func harnessDigest(t tree) (string, error) {
	var files []string
	for _, glob := range frozen() {
		base, deep := strings.CutSuffix(glob, "/**")
		if !deep {
			if _, err := os.Stat(t.path(glob)); err == nil {
				files = append(files, glob)
			}
			continue
		}
		found, err := walkFiles(t, base)
		if err != nil {
			return "", err
		}
		files = append(files, found...)
	}
	return digestFiles(t, files)
}

func digestFiles(t tree, files []string) (string, error) {
	sort.Strings(files)
	all := sha256.New()
	for _, rel := range files {
		sum, err := fileDigest(t.path(rel))
		if err != nil {
			return "", err
		}
		// A hash never fails a write.
		all.Write([]byte(rel + "\x00" + sum + "\n"))
	}
	return hex.EncodeToString(all.Sum(nil)), nil
}

// walkFiles lists the files under a repository-relative directory, skipping interpreter
// caches and editor litter so the digest depends on sources only.
func walkFiles(t tree, rel string) ([]string, error) {
	var files []string
	root := t.path(rel)
	if _, err := os.Stat(root); os.IsNotExist(err) {
		return nil, nil
	}
	err := filepath.WalkDir(root, func(path string, d fs.DirEntry, err error) error {
		if err != nil {
			return err
		}
		name := d.Name()
		if d.IsDir() {
			if name == "__pycache__" {
				return filepath.SkipDir
			}
			return nil
		}
		if strings.HasSuffix(name, ".pyc") || name == ".DS_Store" {
			return nil
		}
		inside, err := filepath.Rel(t.root, path)
		if err != nil {
			return err
		}
		files = append(files, filepath.ToSlash(inside))
		return nil
	})
	return files, err
}

func short(digest string) string {
	if len(digest) > 12 {
		return digest[:12]
	}
	return digest
}
