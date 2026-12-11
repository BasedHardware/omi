package main

import (
	"go/format"
	"strings"
	"testing"
)

const sample = `package sample

import (
	"errors"
	"fmt"
	"log/slog"

	"example.test/backend-go/internal/platform/docstore"
)

type row struct {
	Name string ` + "`json:\"name\"`" + `
}

const window = 500

type Store struct { log *slog.Logger }

func (s *Store) Put(ctx context.Context, call apix.Call, owner string, limit int) error {
	if limit > window {
		return errors.New("too many")
	}
	if err := s.provider.Charge(ctx, call.Operation("charge"), owner); err != nil {
		return fmt.Errorf("charge: %w", err)
	}
	s.log.Info("stored", "owner", owner)
	return s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		if _, err := tx.Get(ref, &row{}); err != nil {
			return err
		}
		tx.Touch(ref)
		w.Header().Set("X-Stored", "1")
		return tx.Merge(ref, map[string]any{"kind": "memory", "n": limit})
	})
}
`

func sitesOf(t *testing.T) []site {
	t.Helper()
	found, err := findSites("sample.go", []byte(sample))
	if err != nil {
		t.Fatal(err)
	}
	return found
}

func pick(t *testing.T, operator, detailPrefix string) site {
	t.Helper()
	for _, s := range sitesOf(t) {
		if s.Operator == operator && strings.HasPrefix(s.Detail, detailPrefix) {
			return s
		}
	}
	t.Fatalf("no %s site starting %q", operator, detailPrefix)
	return site{}
}

func TestEveryMutantOfTheSampleIsValidGoAndDiffersFromIt(t *testing.T) {
	t.Parallel()
	found := sitesOf(t)
	seen := map[string]int{}
	for _, s := range found {
		seen[s.Operator]++
		mutated := apply([]byte(sample), s)
		if string(mutated) == sample {
			t.Errorf("%s at line %d changed nothing", s.Operator, s.Line)
		}
		if _, err := format.Source(mutated); err != nil {
			t.Errorf("%s at line %d is not Go: %v\n%s", s.Operator, s.Line, err, mutated)
		}
	}
	for _, operator := range operators() {
		if seen[operator] == 0 {
			t.Errorf("no %s site in the sample (found %v)", operator, seen)
		}
	}
}

func TestMustKillClassesAreAFencedWriteDeletedAndAPaidCallDuplicated(t *testing.T) {
	t.Parallel()
	if s := pick(t, opDelete, "return tx.Merge("); s.Class != classFencedWrite || s.text != "_ = ref\n_ = map[string]any{\"kind\": \"memory\", \"n\": limit}\nreturn nil" {
		t.Errorf("deleting the fenced write: class %q, replacement %q", s.Class, s.text)
	}
	if s := pick(t, opDelete, "return s.docs.Fenced("); s.Class != classFencedWrite {
		t.Errorf("deleting the whole fenced transaction: class %q", s.Class)
	}
	if s := pick(t, opDuplicate, "if err := s.provider.Charge("); s.Class != classPaidCall {
		t.Errorf("duplicating the paid call: class %q", s.Class)
	}
	// A read, a call that is not a write, and the opposite operator are ordinary mutants.
	for _, s := range []site{
		pick(t, opDelete, "if _, err := tx.Get("), pick(t, opDelete, "tx.Touch("),
		pick(t, opDuplicate, "return tx.Merge("), pick(t, opDelete, "if err := s.provider.Charge("),
	} {
		if s.Class != "" {
			t.Errorf("%s %q is in class %q, want none", s.Operator, s.Detail, s.Class)
		}
	}
}

func TestWordingTagsAndImportsAreNeverMutated(t *testing.T) {
	t.Parallel()
	for _, s := range sitesOf(t) {
		if s.Operator != opConstant {
			continue
		}
		for _, untouchable := range []string{`"too many"`, `"charge: %w"`, `"stored"`, `"errors"`, "json:", "docstore"} {
			if strings.Contains(s.Detail, untouchable) {
				t.Errorf("a constant mutant changes %s", s.Detail)
			}
		}
	}
	for _, want := range []string{`"kind"`, `"memory"`, `500`, `"charge"`} {
		if s := pick(t, opConstant, want); s.text == s.Detail {
			t.Errorf("constant %s was not changed", want)
		}
	}
}

func TestComparisonAndConditionMutants(t *testing.T) {
	t.Parallel()
	if s := pick(t, opSwap, "limit > window"); s.text != ">=" {
		t.Errorf("swap replaced the operator with %q", s.text)
	}
	if s := pick(t, opNegate, "limit > window"); s.text != "!(limit > window)" {
		t.Errorf("negate wrote %q", s.text)
	}
	for _, s := range sitesOf(t) {
		if s.Operator == opSwap && strings.Contains(s.Detail, "nil") {
			t.Errorf("a nil check is swapped (%s): negate-condition already covers it", s.Detail)
		}
	}
}

func TestOrderIsSeededAndDrawsEveryOperatorWithMustKillFirst(t *testing.T) {
	t.Parallel()
	var all []candidate
	for _, s := range sitesOf(t) {
		all = append(all, candidate{site: s, file: "sample.go"})
	}
	key := func(cs []candidate) string {
		var b strings.Builder
		for _, c := range cs {
			b.WriteString(c.Operator + ":" + c.Detail + "\n")
		}
		return b.String()
	}
	first, again, other := order(all, 7), order(all, 7), order(all, 8)
	if len(first) != len(all) || key(first) != key(again) {
		t.Error("the same seed gave a different order")
	}
	if key(first) == key(other) {
		t.Error("another seed gave the same order")
	}
	for i, operator := range operators() {
		if first[i].Operator != operator {
			t.Errorf("draw %d is %s, want %s: the first round holds one of each operator", i, first[i].Operator, operator)
		}
	}
	if first[0].Class != classFencedWrite || first[1].Class != classPaidCall {
		t.Errorf("the first delete and duplicate are %q and %q, want the must-kill ones", first[0].Class, first[1].Class)
	}
}

func TestOnlyACallThatLeavesTheProcessIsAPortCall(t *testing.T) {
	t.Parallel()
	for _, s := range sitesOf(t) {
		if s.Operator != opDelete && s.Operator != opDuplicate {
			continue
		}
		// The log line and the response header are glue: no context, no transaction.
		for _, glue := range []string{"s.log.Info(", "w.Header().Set("} {
			if strings.HasPrefix(s.Detail, glue) {
				t.Errorf("%s mutates %s, which is not a port call", s.Operator, s.Detail)
			}
		}
	}
	// A call handed the context, and one on the transaction, are.
	pick(t, opDelete, "if err := s.provider.Charge(ctx")
	pick(t, opDuplicate, "tx.Touch(")
}
