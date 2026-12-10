package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"sort"
	"strings"
	"time"
)

// emulator is one private project on a loopback Firestore emulator, over REST with the
// owner bypass. The Python recorder seeds and reads the same way
// (testing/port_goldens/snapshot.py), so both sides see identical typed bytes.
type emulator struct {
	base, project, documents string
	client                   *http.Client
}

func newEmulator(host, project string) (*emulator, error) {
	name, _, err := net.SplitHostPort(host)
	if err != nil {
		return nil, fmt.Errorf("FIRESTORE_EMULATOR_HOST=%q is not host:port", host)
	}
	if ip := net.ParseIP(name); name != "localhost" && (ip == nil || !ip.IsLoopback()) {
		return nil, fmt.Errorf("FIRESTORE_EMULATOR_HOST=%q is not a loopback emulator", host)
	}
	return &emulator{
		base: "http://" + host, project: project,
		documents: "projects/" + project + "/databases/(default)/documents",
		client:    &http.Client{Timeout: 30 * time.Second},
	}, nil
}

func (e *emulator) call(ctx context.Context, method, url string, body, into any) error {
	var payload io.Reader
	if body != nil {
		data, err := json.Marshal(body)
		if err != nil {
			return err
		}
		payload = bytes.NewReader(data)
	}
	req, err := http.NewRequestWithContext(ctx, method, url, payload)
	if err != nil {
		return err
	}
	req.Header.Set("Authorization", "Bearer owner")
	req.Header.Set("Content-Type", "application/json")
	resp, err := e.client.Do(req)
	if err != nil {
		return fmt.Errorf("emulator %s: %w", method, err)
	}
	raw, err := readBody(resp)
	if err != nil {
		return fmt.Errorf("emulator %s: %w", method, err)
	}
	if resp.StatusCode >= 300 {
		return fmt.Errorf("emulator %s %s: status %d: %.200s", method, url, resp.StatusCode, raw)
	}
	if into == nil || len(bytes.TrimSpace(raw)) == 0 {
		return nil
	}
	return decodeJSON(raw, into)
}

// readBody reads a response to its end and closes it, reporting either failure.
func readBody(resp *http.Response) ([]byte, error) {
	raw, err := io.ReadAll(resp.Body)
	return raw, errors.Join(err, resp.Body.Close())
}

func (e *emulator) clear(ctx context.Context) error {
	return e.call(ctx, http.MethodDelete, e.base+"/emulator/v1/projects/"+e.project+"/databases/(default)/documents", nil, nil)
}

func (e *emulator) seed(ctx context.Context, documents map[string]map[string]any) error {
	paths := make([]string, 0, len(documents))
	for path := range documents {
		paths = append(paths, path)
	}
	sort.Strings(paths)
	var writes []any
	for _, path := range paths {
		fields, _ := documents[path]["fields"].(map[string]any)
		if fields == nil {
			fields = map[string]any{}
		}
		writes = append(writes, map[string]any{"update": map[string]any{
			"name": e.documents + "/" + path, "fields": mapReferences(fields, e.absolute),
		}})
	}
	for start := 0; start < len(writes); start += 400 {
		batch := writes[start:min(start+400, len(writes))]
		if err := e.call(ctx, http.MethodPost, e.base+"/v1/"+e.documents+":commit", map[string]any{"writes": batch}, nil); err != nil {
			return err
		}
	}
	return nil
}

// dump reads every document in the project.
func (e *emulator) dump(ctx context.Context) (map[string]any, error) {
	query := map[string]any{"structuredQuery": map[string]any{"from": []any{map[string]any{"allDescendants": true}}}}
	var rows []struct {
		Document *struct {
			Name   string         `json:"name"`
			Fields map[string]any `json:"fields"`
		} `json:"document"`
	}
	if err := e.call(ctx, http.MethodPost, e.base+"/v1/"+e.documents+":runQuery", query, &rows); err != nil {
		return nil, err
	}
	out := map[string]any{}
	for _, row := range rows {
		if row.Document == nil {
			continue
		}
		_, path, _ := strings.Cut(row.Document.Name, "/documents/")
		fields := row.Document.Fields
		if fields == nil {
			fields = map[string]any{}
		}
		out[path] = map[string]any{"fields": mapReferences(fields, relative)}
	}
	return out, nil
}

func (e *emulator) absolute(ref string) string {
	if strings.HasPrefix(ref, "projects/") {
		return ref
	}
	return e.documents + "/" + ref
}

func relative(ref string) string {
	if _, path, found := strings.Cut(ref, "/documents/"); found {
		return path
	}
	return ref
}

// mapReferences rewrites every referenceValue: a reference names its project, and a case
// stores the document path only.
func mapReferences(value any, change func(string) string) any {
	switch v := value.(type) {
	case map[string]any:
		out := make(map[string]any, len(v))
		for key, child := range v {
			if ref, ok := child.(string); ok && key == "referenceValue" {
				out[key] = change(ref)
				continue
			}
			out[key] = mapReferences(child, change)
		}
		return out
	case []any:
		out := make([]any, len(v))
		for i, child := range v {
			out[i] = mapReferences(child, change)
		}
		return out
	}
	return value
}

// changedDocuments returns only the documents that differ; a deleted document is nil.
func changedDocuments(before, after map[string]any) map[string]any {
	out := map[string]any{}
	for path, doc := range after {
		if !jsonEqual(before[path], doc) {
			out[path] = doc
		}
	}
	for path := range before {
		if _, kept := after[path]; !kept {
			out[path] = nil
		}
	}
	return out
}

func jsonEqual(a, b any) bool {
	if a == nil || b == nil {
		return a == nil && b == nil
	}
	c := &comparison{}
	c.value("", a, b)
	return len(c.differences) == 0
}
