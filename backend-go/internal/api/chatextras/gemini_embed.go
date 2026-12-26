package chatextras

import (
	"context"
	"encoding/json"
	"math"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type embedGroup struct {
	task, title string
	indexes     []int
	texts       []string
}

func embedText(item object) (string, string) {
	parts := list(asObject(item["content"])["parts"])
	if len(parts) == 0 || !has(asObject(parts[0]), "text") {
		return "", "embedding request requires content.parts[0].text"
	}
	text := stringOf(asObject(parts[0])["text"])
	if text == "" {
		return "", "embedding text must be a non-empty string"
	}
	return text, ""
}

func embedLabel(v any) (string, bool) {
	label := strings.TrimSpace(stringOf(v))
	return label, v == nil || label != ""
}

func groupEmbeddings(body object, batch bool) ([]embedGroup, int, string) {
	items := []any{body}
	if batch {
		items = list(body["requests"])
		if len(items) == 0 || len(items) > 100 {
			return nil, 0, "batch embedding requires between 1 and 100 requests"
		}
	}
	var groups []embedGroup
	indices := map[[2]string]int{}
	for i, raw := range items {
		item := asObject(raw)
		if item == nil {
			return nil, 0, "each batch embedding request must be an object"
		}
		text, problem := embedText(item)
		if batch && problem != "" {
			return nil, 0, problem
		}
		task, ok := embedLabel(alt(item, "taskType", "task_type"))
		if !ok {
			return nil, 0, "invalid embedding taskType"
		}
		title, ok := embedLabel(item["title"])
		if !ok {
			return nil, 0, "invalid embedding title"
		}
		if problem != "" {
			return nil, 0, problem
		}
		key := [2]string{task, title}
		j, exists := indices[key]
		if !exists {
			j = len(groups)
			indices[key] = j
			groups = append(groups, embedGroup{task: task, title: title})
		}
		groups[j].texts = append(groups[j].texts, text)
		groups[j].indexes = append(groups[j].indexes, i)
	}
	return groups, len(items), ""
}

func vectorOf(raw any) []apix.Float {
	values, ok := raw.([]any)
	if !ok {
		return nil
	}
	vector := make([]apix.Float, len(values))
	for i, v := range values {
		var f float64
		var err error
		switch n := v.(type) {
		case bool:
			if n {
				f = 1
			}
		case json.Number:
			f, err = n.Float64()
		case string:
			f, err = strconv.ParseFloat(strings.TrimSpace(n), 64)
		default:
			return nil
		}
		if err != nil || math.IsInf(f, 0) || math.IsNaN(f) {
			return nil
		}
		vector[i] = apix.Float(f)
	}
	return vector
}

func (g embedGroup) assign(data []any, ordered []object) string {
	if len(data) != len(g.texts) {
		return "gateway embeddings response had the wrong item count"
	}
	for i, v := range data {
		item := asObject(v)
		if n, ok := item["index"].(json.Number); ok {
			if index, err := n.Int64(); err == nil {
				i = int(index)
			}
		}
		if i < 0 || i >= len(g.indexes) {
			continue
		}
		if vector := vectorOf(item["embedding"]); vector != nil {
			ordered[g.indexes[i]] = object{"values": vector}
		}
	}
	for _, i := range g.indexes {
		if ordered[i] == nil {
			return "gateway embeddings response had a missing vector"
		}
	}
	return ""
}

func (p Gemini) embed(ctx context.Context, c apix.Call, r proxyCall, body object) apix.Output {
	batch := r.action == batchAction
	groups, size, problem := groupEmbeddings(body, batch)
	if problem != "" {
		return r.failure(400, "validation_rejected", problem)
	}
	ordered := make([]object, size)
	for i, g := range groups {
		req := r
		req.ID = p.Provider.RequestID(r.ID, i)
		req.Payload = object{"model": r.route, "input": g.texts}
		if g.task != "" {
			req.Payload["task_type"] = g.task
		}
		if g.title != "" {
			req.Payload["title"] = g.title
		}
		response, failed := p.run(ctx, c, req)
		if failed.Status != 0 {
			failed.Header["X-Request-Id"] = r.ID
			failed.Header["X-Omi-Request-Id"] = r.ID
			if v := asObject(failed.Body); v != nil {
				v["request_id"] = r.ID
			}
			return failed
		}
		if msg := g.assign(list(response["data"]), ordered); msg != "" {
			return r.failure(502, "invalid_response", msg)
		}
	}
	result := object{"embeddings": ordered}
	if !batch {
		result = object{"embedding": ordered[0]}
	}
	return apix.Output{Header: r.headers("llm_gateway"), Body: result}
}
