package main

import (
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"os"
	"sort"
	"strings"
	"time"
)

// comparatorMutation is one way an observation can be wrong that the comparator must
// report. parity/mutations.json lists them; the code that applies each one is here.
type comparatorMutation struct {
	ID     string `json:"id"`
	Expect string `json:"expect"`
	What   string `json:"what"`
}

type mutationFile struct {
	Version    int                  `json:"version"`
	Comparator []comparatorMutation `json:"comparator"`
}

// appliers holds the code for every comparator mutation. Each returns false when the
// mutation has nothing to act on in this outcome.
func appliers() map[string]func(o *outcome, c *caseFile) bool {
	return map[string]func(o *outcome, c *caseFile) bool{
		"drop-write":            dropWrite,
		"add-write":             addWrite,
		"duplicate-paid-effect": duplicateEffect,
		"reorder-effects":       reorderEffects,
		"change-status":         func(o *outcome, _ *caseFile) bool { o.Status++; return true },
		"missing-to-null":       missingToNull,
		"double-read-count":     func(o *outcome, _ *caseFile) bool { o.Cost.Reads *= 2; return o.Cost.Reads > 0 },
		"remove-fence-refusal":  removeFenceRefusal,
		"drop-set-member": func(o *outcome, c *caseFile) bool {
			if c.ID != "selftest-synthetic-normalization" {
				return false
			}
			body, ok := o.Body.(map[string]any)
			if !ok {
				return false
			}
			body["members"] = []any{"a"}
			return true
		},
		"change-go-only-header": func(o *outcome, c *caseFile) bool {
			for name := range c.GoOnlyHeaders {
				o.Headers[strings.ToLower(name)] += "-changed"
				return true
			}
			return false
		},
		"malform-generated-id": func(o *outcome, c *caseFile) bool {
			if c.ID != "selftest-synthetic-normalization" {
				return false
			}
			body, ok := o.Body.(map[string]any)
			if !ok {
				return false
			}
			body["id"] = strings.Repeat("g", 32)
			return true
		},
	}
}

func loadMutations(t tree) ([]comparatorMutation, error) {
	data, err := os.ReadFile(t.goPath("parity/mutations.json"))
	if err != nil {
		return nil, err
	}
	var file mutationFile
	if err := json.Unmarshal(data, &file); err != nil {
		return nil, fmt.Errorf("parity/mutations.json: %w", err)
	}
	known := appliers()
	for _, m := range file.Comparator {
		if known[m.ID] == nil {
			return nil, fmt.Errorf("parity/mutations.json lists comparator mutation %q, which tools/parity does not implement", m.ID)
		}
	}
	if len(file.Comparator) != len(known) {
		return nil, fmt.Errorf("parity/mutations.json lists %d comparator mutations, tools/parity implements %d", len(file.Comparator), len(known))
	}
	return file.Comparator, nil
}

func writtenPaths(o *outcome) []string {
	var paths []string
	for path, doc := range o.FirestoreAfter {
		if doc != nil {
			paths = append(paths, path)
		}
	}
	sort.Strings(paths)
	return paths
}

func dropWrite(o *outcome, _ *caseFile) bool {
	paths := writtenPaths(o)
	if len(paths) == 0 {
		return false
	}
	delete(o.FirestoreAfter, paths[0])
	return true
}

func addWrite(o *outcome, _ *caseFile) bool {
	if o.FirestoreAfter == nil {
		o.FirestoreAfter = map[string]any{}
	}
	o.FirestoreAfter["parity_selftest/added"] = map[string]any{"fields": map[string]any{}}
	return true
}

func duplicateEffect(o *outcome, _ *caseFile) bool {
	if len(o.Effects) == 0 {
		return false
	}
	o.Effects = append(o.Effects, o.Effects[0])
	return true
}

func reorderEffects(o *outcome, _ *caseFile) bool {
	for i := 1; i < len(o.Effects); i++ {
		if o.Effects[i] != o.Effects[0] {
			o.Effects[0], o.Effects[i] = o.Effects[i], o.Effects[0]
			return true
		}
	}
	return false
}

// missingToNull adds a null where Python has no field: in the first written document, or
// else in the response body's first object.
func missingToNull(o *outcome, _ *caseFile) bool {
	const field = "parity_selftest_null"
	if paths := writtenPaths(o); len(paths) > 0 {
		if doc, ok := o.FirestoreAfter[paths[0]].(map[string]any); ok {
			if fields, ok := doc["fields"].(map[string]any); ok {
				fields[field] = map[string]any{"nullValue": nil}
				return true
			}
		}
	}
	switch body := o.Body.(type) {
	case map[string]any:
		body[field] = nil
		return true
	case []any:
		for _, item := range body {
			if object, ok := item.(map[string]any); ok {
				object[field] = nil
				return true
			}
		}
	}
	return false
}

// removeFenceRefusal turns a refusal that wrote nothing into a success that wrote: what a
// draft that lost its deletion fence would do. It applies to a case that asserts a fence.
func removeFenceRefusal(o *outcome, c *caseFile) bool {
	fenced := false
	for _, rule := range c.Rules {
		fenced = fenced || strings.Contains(rule, "fence")
	}
	if !fenced || o.Status < 400 || len(writtenPaths(o)) > 0 {
		return false
	}
	o.Status = 200
	return addWrite(o, c)
}

// syntheticCases are built-in cases that give every mutation something to act on, whatever
// the unit's own corpus holds (a unit with no provider has no effects to duplicate).
func syntheticCases() []*caseFile {
	doc := map[string]any{"fields": map[string]any{"name": map[string]any{"stringValue": "synthetic"}}}
	paid := effect{Lane: "llm.chat", Method: "POST", Path: "/v1/chat/completions", BodySHA256: strings.Repeat("a", 64)}
	hook := effect{Lane: "webhook", Method: "POST", Path: "/hook", BodySHA256: strings.Repeat("b", 64)}
	return []*caseFile{
		{
			ID: "selftest-synthetic-write-and-effects", Rules: []string{"selftest.write"},
			Then: &outcome{
				Status: 200, Headers: map[string]string{"content-type": "application/json"},
				Body:           map[string]any{"id": "synthetic", "items": []any{map[string]any{"n": json.Number("1")}}},
				FirestoreAfter: map[string]any{"users/uid-test-1/things/t1": doc, "users/uid-test-1/things/t0": nil},
				Effects:        []effect{paid, hook},
				Cost:           cost{Reads: 3, Writes: 1, Deletes: 1, LLMCalls: map[string]int64{"llm.chat": 1}, LLMPromptBytes: 40},
			},
		},
		{
			ID: "selftest-synthetic-fence-refusal", Rules: []string{"selftest.deletion-fence"},
			Then: &outcome{
				Status: 403, Headers: map[string]string{"content-type": "application/json"},
				Body:           map[string]any{"detail": map[string]any{"code": "account_deletion_in_progress"}},
				FirestoreAfter: map[string]any{}, Cost: cost{Reads: 1},
			},
		},
		{
			ID:            "selftest-synthetic-normalization",
			Normalize:     []string{ruleSetOrder, ruleGeneratedID},
			SetOrderPaths: []string{"/body/members"},
			GoOnlyHeaders: map[string]string{"X-Omi-Catalog-Age": "0"},
			Then: &outcome{Status: 200, Body: map[string]any{
				"members": []any{"a", "b"}, "id": strings.Repeat("a", 32),
			}},
		},
	}
}

type mutationCount struct{ applied, detected int }

// selftest applies every comparator mutation to every case it fits and requires the
// comparator to report each one. It needs no Go draft and no service.
func selftest(cases []*caseFile, mutations []comparatorMutation) (map[string]*mutationCount, []string) {
	counts := map[string]*mutationCount{}
	var missed []string
	apply := appliers()
	for _, m := range mutations {
		counts[m.ID] = &mutationCount{}
	}
	for _, one := range cases {
		base := one.Then
		if one.ExpectGo != nil {
			base = one.ExpectGo
		}
		baseline := cloneOutcome(base)
		if baseline.Headers == nil {
			baseline.Headers = map[string]string{}
		}
		for name, value := range one.GoOnlyHeaders {
			baseline.Headers[strings.ToLower(name)] = value
		}
		if one.ID == "selftest-synthetic-normalization" {
			baseline.Body = map[string]any{"members": []any{"b", "a"}, "id": strings.Repeat("b", 32)}
		}
		goWindow := window{from: time.Time{}, to: time.Time{}}
		// Recorded outcomes already contain token digests. The token selftest
		// below exercises the raw Go response through compare.
		clean, err := one.compareRecorded(base, baseline, goWindow)
		if err != nil || len(clean.differences) != 0 {
			missed = append(missed, one.ID+": the unmutated case did not compare cleanly")
			continue
		}
		for _, m := range mutations {
			mutated := cloneOutcome(baseline)
			if !apply[m.ID](mutated, one) {
				continue
			}
			counts[m.ID].applied++
			compared, err := one.compareRecorded(base, mutated, goWindow)
			if err == nil && reports(compared, m.Expect) {
				counts[m.ID].detected++
				continue
			}
			missed = append(missed, one.ID+": "+m.ID+" was not reported as "+m.Expect)
		}
	}
	return counts, missed
}

func reports(c *comparison, kind string) bool {
	for _, d := range c.differences {
		if d.Kind == kind {
			return true
		}
	}
	return false
}

func cmdSelftest(_ context.Context, t tree, args []string, stdout, stderr io.Writer) int {
	flags := flag.NewFlagSet("selftest", flag.ContinueOnError)
	flags.SetOutput(stderr)
	unitID := flags.String("unit", "", "unit id; empty checks every unit that has a corpus")
	if err := flags.Parse(args); err != nil || flags.NArg() != 0 {
		return exitSetup
	}
	reg, err := t.registry()
	if err != nil {
		return setupError(stderr, err)
	}
	mutations, err := loadMutations(t)
	if err != nil {
		return setupError(stderr, err)
	}
	ids := reg.ids()
	if *unitID != "" {
		if _, err := reg.unit(*unitID); err != nil {
			return setupError(stderr, err)
		}
		ids = []string{*unitID}
	}
	out := &printer{w: stdout}
	status := exitOK
	tokenApplied, tokenMissed := tokenSelftest()
	out.f("TOKEN-SELFTEST applied=%d detected=%d missed=%d\n", tokenApplied, tokenApplied-len(tokenMissed), len(tokenMissed))
	for _, miss := range tokenMissed {
		out.f("MISSED %s\n", miss)
	}
	if len(tokenMissed) > 0 {
		status = exitDiff
	}
	for _, id := range ids {
		corp, err := loadCorpus(t.corpusDir(id))
		if err != nil {
			return setupError(stderr, err)
		}
		recorded := corp.recorded()
		if len(recorded) == 0 && *unitID == "" {
			continue
		}
		if len(recorded) == 0 {
			return setupError(stderr, fmt.Errorf("unit %s has no recorded case", id))
		}
		counts, missed := selftest(append(recorded, syntheticCases()...), mutations)
		applied, detected := 0, 0
		for _, m := range mutations {
			out.f("MUTATION %-22s applied=%d detected=%d\n", m.ID, counts[m.ID].applied, counts[m.ID].detected)
			applied, detected = applied+counts[m.ID].applied, detected+counts[m.ID].detected
			if counts[m.ID].applied == 0 {
				missed = append(missed, m.ID+": applied to no case")
			}
		}
		for _, miss := range missed {
			out.f("MISSED %s\n", miss)
		}
		out.f("SELFTEST unit=%s mutations=%d cases=%d applied=%d detected=%d missed=%d\n",
			id, len(mutations), len(recorded)+len(syntheticCases()), applied, detected, len(missed))
		if len(missed) > 0 {
			status = exitDiff
		}
	}
	return finish(stderr, out, status)
}
