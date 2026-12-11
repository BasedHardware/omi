package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"strings"
)

const (
	caseSchema     = "parity-case/v1"
	manifestSchema = "parity-manifest/v1"
	// serverTime replaces an instant that follows the real clock on either side.
	serverTime = "<server-timestamp>"
)

// caseFile is one parity-case/v1 file. `then` is written only by the Python recorder.
type caseFile struct {
	Schema        string            `json:"schema"`
	Unit          string            `json:"unit"`
	ID            string            `json:"id"`
	Rules         []string          `json:"rules"`
	Given         given             `json:"given"`
	When          when              `json:"when"`
	Then          *outcome          `json:"then"`
	Normalize     []string          `json:"normalize"`
	SetOrderPaths []string          `json:"set_order_paths"`
	GoOnlyHeaders map[string]string `json:"go_only_headers"`
	ExpectGo      *outcome          `json:"expect_go"`
	Python        *pythonRef        `json:"python"`

	sha string
}

type given struct {
	Clock        string                    `json:"clock"`
	IDSeed       int64                     `json:"id_seed"`
	Firestore    map[string]map[string]any `json:"firestore"`
	Redis        map[string]string         `json:"redis"`
	RedisSets    map[string][]string       `json:"redis_sets"`
	RedisDown    bool                      `json:"redis_down"`
	RedisObserve []string                  `json:"redis_observe"`
	Providers    []providerRow             `json:"providers"`
	Faults       []fault                   `json:"faults"`
}

type fault struct {
	Port  string `json:"port"`
	Nth   int    `json:"nth"`
	Fault string `json:"fault"`
}

type providerRow struct {
	Lane  string `json:"lane"`
	Match struct {
		Method        string            `json:"method"`
		Path          string            `json:"path"`
		Query         map[string]string `json:"query"`
		QueryContains map[string]string `json:"query_contains"`
		BodyContains  []string          `json:"body_contains"`
	} `json:"match"`
	Respond struct {
		Status int `json:"status"`
		JSON   any `json:"json"`
	} `json:"respond"`
}

type when struct {
	Method  string          `json:"method"`
	Path    string          `json:"path"`
	Query   [][2]string     `json:"query"`
	Headers [][2]string     `json:"headers"`
	JSON    json.RawMessage `json:"json"`
	Text    *string         `json:"text"`
	Body    *string         `json:"body"`
}

// outcome is what one side did: the response, the documents it changed, the calls it made
// and what they cost.
type outcome struct {
	Status         int               `json:"status"`
	Headers        map[string]string `json:"headers"`
	Body           any               `json:"body"`
	FirestoreAfter map[string]any    `json:"firestore_after"`
	RedisAfter     map[string]any    `json:"redis_after,omitempty"`
	Effects        []effect          `json:"effects"`
	Cost           cost              `json:"cost"`
}

type effect struct {
	Lane       string `json:"lane"`
	Method     string `json:"method"`
	Path       string `json:"path"`
	BodySHA256 string `json:"body_sha256"`
}

type cost struct {
	GateReads      int64            `json:"firestore_gate_reads,omitempty"`
	FenceReads     int64            `json:"firestore_fence_reads,omitempty"`
	Reads          int64            `json:"firestore_reads"`
	Writes         int64            `json:"firestore_writes"`
	Deletes        int64            `json:"firestore_deletes"`
	LLMCalls       map[string]int64 `json:"llm_calls"`
	LLMPromptBytes int64            `json:"llm_prompt_bytes"`
}

type pythonRef struct {
	Commit   string `json:"commit"`
	Recorder string `json:"recorder"`
}

type manifest struct {
	Schema        string            `json:"schema"`
	Unit          string            `json:"unit"`
	Python        pythonRef         `json:"python"`
	PythonSources map[string]string `json:"python_sources"`
	Cases         []manifestCase    `json:"cases"`
}

type manifestCase struct {
	ID     string `json:"id"`
	SHA256 string `json:"sha256"`
}

// decodeJSON reads JSON keeping numbers exact, so 1 and 1.0 compare by value, not by text.
func decodeJSON(data []byte, into any) error {
	dec := json.NewDecoder(bytes.NewReader(data))
	dec.UseNumber()
	return dec.Decode(into)
}

func loadCase(path string) (*caseFile, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	var c caseFile
	if err = decodeJSON(data, &c); err != nil {
		return nil, fmt.Errorf("%s: %w", filepath.Base(path), err)
	}
	if c.Schema != caseSchema {
		return nil, fmt.Errorf("%s: schema is %q, want %q", filepath.Base(path), c.Schema, caseSchema)
	}
	if c.ID != strings.TrimSuffix(filepath.Base(path), ".json") {
		return nil, fmt.Errorf("%s: id %q must equal the file name", filepath.Base(path), c.ID)
	}
	c.sha, err = fileDigest(path)
	return &c, err
}

// corpus is a unit's case directory as it is on disk.
type corpus struct {
	dir      string
	manifest *manifest
	cases    []*caseFile
}

func (t tree) corpusDir(unit string) string { return t.goPath("parity/corpus/" + unit) }

// loadCorpus reads every case file and the manifest. A missing directory or manifest is
// returned as an empty corpus: the caller reports it as nothing to execute.
func loadCorpus(dir string) (*corpus, error) {
	c := &corpus{dir: dir}
	entries, err := os.ReadDir(dir)
	if os.IsNotExist(err) {
		return c, nil
	}
	if err != nil {
		return nil, err
	}
	for _, entry := range entries {
		name := entry.Name()
		switch {
		case entry.IsDir() || !strings.HasSuffix(name, ".json") || name == "openapi.json":
		case name == "MANIFEST.json":
			data, err := os.ReadFile(filepath.Join(dir, name))
			if err != nil {
				return nil, err
			}
			c.manifest = &manifest{}
			if err := decodeJSON(data, c.manifest); err != nil {
				return nil, fmt.Errorf("MANIFEST.json: %w", err)
			}
		default:
			one, err := loadCase(filepath.Join(dir, name))
			if err != nil {
				return nil, err
			}
			c.cases = append(c.cases, one)
		}
	}
	sort.Slice(c.cases, func(i, j int) bool { return c.cases[i].ID < c.cases[j].ID })
	return c, nil
}

// manifestProblems lists every way the case files disagree with the manifest. The score's
// denominator is the manifest's count, so a deleted or edited case fails the run instead of
// lowering nothing.
func (c *corpus) manifestProblems(unit string) []string {
	if c.manifest == nil {
		return nil
	}
	var problems []string
	if c.manifest.Schema != manifestSchema || c.manifest.Unit != unit {
		problems = append(problems, fmt.Sprintf("MANIFEST.json is for schema %q unit %q", c.manifest.Schema, c.manifest.Unit))
	}
	byID := map[string]*caseFile{}
	for _, one := range c.cases {
		byID[one.ID] = one
		if one.Unit != unit {
			problems = append(problems, fmt.Sprintf("%s: unit is %q", one.ID, one.Unit))
		}
	}
	listed := map[string]bool{}
	for _, entry := range c.manifest.Cases {
		listed[entry.ID] = true
		one, ok := byID[entry.ID]
		switch {
		case !ok:
			problems = append(problems, entry.ID+": listed in the manifest but its file is missing")
		case one.sha != entry.SHA256:
			problems = append(problems, entry.ID+": file differs from the manifest digest (edited after recording?)")
		}
	}
	for _, one := range c.cases {
		if !listed[one.ID] && one.Then != nil {
			problems = append(problems, one.ID+": has a `then` but is not in the manifest (record it: make parity-record)")
		}
	}
	return problems
}

// unrecorded lists cases still waiting for the recorder.
func (c *corpus) unrecorded() []string {
	var ids []string
	for _, one := range c.cases {
		if one.Then == nil {
			ids = append(ids, one.ID)
		}
	}
	return ids
}

// recorded returns the manifest's cases, in manifest order, that have a file.
func (c *corpus) recorded() []*caseFile {
	if c.manifest == nil {
		return nil
	}
	byID := map[string]*caseFile{}
	for _, one := range c.cases {
		byID[one.ID] = one
	}
	var out []*caseFile
	for _, entry := range c.manifest.Cases {
		if one, ok := byID[entry.ID]; ok && one.Then != nil {
			out = append(out, one)
		}
	}
	return out
}

// staleSources lists python_sources whose bytes no longer match the manifest.
func (c *corpus) staleSources(t tree) ([]string, error) {
	if c.manifest == nil {
		return nil, nil
	}
	var stale []string
	for rel, want := range c.manifest.PythonSources {
		got, err := sourceDigest(t, rel)
		if err != nil {
			return nil, err
		}
		if got != want {
			stale = append(stale, rel)
		}
	}
	sort.Strings(stale)
	return stale, nil
}
