package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"maps"
	"net/http"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/apiddiff"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// stores resets, seeds and reads the disposable state both servers share. It reaches the
// emulator directly, never through the proxy.
type stores struct {
	client  *http.Client
	base    string
	project string
	redis   *redisx.Client
	ignored []string // document patterns left out of snapshots
}

func (s stores) documents() string {
	return "projects/" + s.project + "/databases/(default)/documents"
}

func (s stores) call(ctx context.Context, method, path string, body, out any) error {
	data, err := json.Marshal(body)
	if err != nil {
		return err
	}
	req, err := http.NewRequestWithContext(ctx, method, s.base+path, bytes.NewReader(data))
	if err != nil {
		return err
	}
	req.Header.Set("Authorization", "Bearer owner")
	req.Header.Set("Content-Type", "application/json")
	resp, err := s.client.Do(req)
	if err != nil {
		return err
	}
	data, err = io.ReadAll(resp.Body)
	if err = errors.Join(err, resp.Body.Close()); err != nil {
		return err
	}
	if resp.StatusCode != http.StatusOK {
		return fmt.Errorf("firestore emulator answered %d: %.300s", resp.StatusCode, data)
	}
	if out == nil {
		return nil
	}
	d := json.NewDecoder(bytes.NewReader(data))
	d.UseNumber()
	return d.Decode(out)
}

func (s stores) write(ctx context.Context, docs apiddiff.Documents) error {
	var writes []any
	for _, path := range slices.Sorted(maps.Keys(docs)) {
		fields := docs[path].Fields
		if fields == nil {
			fields = map[string]any{}
		}
		writes = append(writes, map[string]any{"update": map[string]any{"name": s.documents() + "/" + path, "fields": fields}})
	}
	for batch := range slices.Chunk(writes, 400) {
		if err := s.call(ctx, http.MethodPost, "/v1/"+s.documents()+":commit", map[string]any{"writes": batch}, nil); err != nil {
			return err
		}
	}
	return nil
}

// reset replaces everything in the project and the Redis database with the seed.
func (s stores) reset(ctx context.Context, docs apiddiff.Documents, keys map[string]string) error {
	if err := s.call(ctx, http.MethodDelete, "/emulator/v1/"+s.documents(), nil, nil); err != nil {
		return err
	}
	if s.redis != nil {
		if _, err := s.redis.Do(ctx, "FLUSHDB"); err != nil {
			return err
		}
		for key, value := range keys {
			if _, err := s.redis.Do(ctx, "SET", key, value); err != nil {
				return err
			}
		}
	}
	return s.write(ctx, docs)
}

// snapshot reads every document, and the named Redis keys or with allRedis every key too.
func (s stores) snapshot(ctx context.Context, keys []string, allRedis bool) (apiddiff.Snapshot, error) {
	out := apiddiff.Snapshot{Firestore: map[string]any{}, Redis: map[string]any{}}
	var rows []struct {
		Document *struct {
			Name   string         `json:"name"`
			Fields map[string]any `json:"fields"`
		} `json:"document"`
	}
	query := map[string]any{"structuredQuery": map[string]any{"from": []any{map[string]any{"allDescendants": true}}}}
	if err := s.call(ctx, http.MethodPost, "/v1/"+s.documents()+":runQuery", query, &rows); err != nil {
		return out, err
	}
	for _, row := range rows {
		if row.Document == nil {
			continue
		}
		if _, path, _ := strings.Cut(row.Document.Name, "/documents/"); !apiddiff.MatchesAny(s.ignored, path) {
			out.Firestore[path] = map[string]any{"fields": row.Document.Fields}
		}
	}
	if allRedis {
		stored, err := s.redis.Do(ctx, "KEYS", "*")
		if err != nil {
			return out, err
		}
		keys = slices.Clone(keys)
		for _, item := range stored.Items {
			keys = append(keys, item.Str)
		}
	}
	for _, key := range keys {
		value, err := s.observe(ctx, key)
		if err != nil {
			return out, fmt.Errorf("redis key %q: %w", key, err)
		}
		out.Redis[key] = value
	}
	return out, nil
}

// observe reads one key as JSON-like values. Sets are sorted and hashes are objects.
func (s stores) observe(ctx context.Context, key string) (any, error) {
	kind, err := s.redis.Do(ctx, "TYPE", key)
	if err != nil {
		return nil, err
	}
	out := map[string]any{"type": kind.Str}
	commands := map[string][]string{
		"none": nil, "string": {"GET", key}, "set": {"SMEMBERS", key}, "hash": {"HGETALL", key},
		"list": {"LRANGE", key, "0", "-1"}, "zset": {"ZRANGE", key, "0", "-1", "WITHSCORES"},
	}
	command, ok := commands[kind.Str]
	if !ok {
		return nil, fmt.Errorf("unsupported type %s", kind.Str)
	}
	if command == nil {
		return out, nil
	}
	value, err := s.redis.Do(ctx, command...)
	if err != nil {
		return nil, err
	}
	var items []string
	for _, item := range value.Items {
		items = append(items, item.Str)
	}
	switch kind.Str {
	case "string":
		out["value"] = value.Str
	case "hash":
		fields := map[string]any{}
		for pair := range slices.Chunk(items, 2) {
			fields[pair[0]] = pair[len(pair)-1]
		}
		out["value"] = fields
	case "set":
		slices.Sort(items)
		out["value"] = list(items)
	default:
		out["value"] = list(items)
	}
	ttl, err := s.redis.Do(ctx, "TTL", key)
	if err != nil {
		return nil, err
	}
	out[apiddiff.TTLField] = ttl.Int
	return out, nil
}

func list(items []string) []any {
	out := make([]any, len(items))
	for i, item := range items {
		out[i] = item
	}
	return out
}
