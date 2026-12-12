package userdatawrite

import (
	"bytes"
	"encoding/json"
	"regexp"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func invalid(key string) *apix.Error {
	return apix.Invalid(apix.Issue{Type: "value_error", Loc: []any{"body", key}, Msg: "Invalid value"})
}

func query(in apix.Input, key string) (string, bool) {
	if in.Query != nil {
		if v := in.Query(key); len(v) > 0 {
			return v[len(v)-1], true
		}
	}
	return "", false
}

func boolean(v any) (bool, bool) {
	switch val := v.(type) {
	case bool:
		return val, true
	case float64:
		return val == 1, val == 1 || val == 0
	case string:
		switch strings.ToLower(val) {
		case "true", "1", "yes", "on", "t", "y":
			return true, true
		case "false", "0", "no", "off", "f", "n":
			return false, true
		}
	}
	return false, false
}

func decode(op string, in apix.Input) (Command, *apix.Error) {
	c := Command{Op: op, Fields: Document{}}
	if in.Path != nil {
		key := "memory_id"
		switch op {
		case "resolve":
			key = "review_id"
		case "actions":
			key = "conversation_id"
		}
		c.ID = in.Path(key)
	}
	switch op {
	case "clear":
		scope, ok := query(in, "scope")
		if !ok {
			scope = "all"
		}
		if scope != "all" && scope != "default" {
			return c, apix.Invalid(apix.Issue{Type: "literal_error", Loc: []any{"query", "scope"}})
		}
		c.Value = scope
	case "delete", "actions":
	case "review", "baseline":
		v, _ := query(in, "value")
		b, ok := boolean(v)
		if !ok {
			return c, apix.Invalid(apix.Issue{Type: "bool_parsing", Loc: []any{"query", "value"}})
		}
		if op == "review" {
			c.Fields["reviewed"] = true
			c.Fields["user_review"] = b
		} else {
			c.Fields["is_baseline"] = b
		}
	case "edit", "visibility":
		return mutationValue(c, in)
	default:
		var body Document
		if json.Unmarshal(in.Body, &body) != nil || body == nil {
			return c, invalid("body")
		}
		return decodeBody(c, body)
	}
	return c, nil
}

func mutationValue(c Command, in apix.Input) (Command, *apix.Error) {
	b := bytes.TrimSpace(in.Body)
	v, ok := query(in, "value")
	if len(b) > 0 && string(b) != "null" {
		var obj Document
		if json.Unmarshal(b, &obj) != nil || len(obj) != 1 {
			return c, invalid("value")
		}
		v, ok = obj["value"].(string)
	}
	if !ok {
		return c, Refusal(422, "Missing memory mutation value")
	}
	if c.Op == "visibility" && v != "private" && v != "public" {
		return c, Refusal(400, "Invalid visibility value")
	}
	c.Value = v
	return c, nil
}

func decodeBody(c Command, d Document) (Command, *apix.Error) {
	switch c.Op {
	case "read":
		for k, v := range d {
			if k != "is_read" && k != "is_dismissed" {
				return c, invalid(k)
			}
			if v == nil {
				continue
			}
			b, ok := boolean(v)
			if !ok {
				return c, invalid(k)
			}
			c.Fields[k] = b
		}
		if len(c.Fields) == 0 {
			return c, Refusal(422, "Missing memory read mutation value")
		}
	case "revert":
		v, valid := d["operation_id"].(string)
		if !valid || len(d) != 1 || !regexp.MustCompile("(?i)^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$").MatchString(v) {
			return c, invalid("operation_id")
		}
		c.Value = strings.ToLower(v)
	case "resolve":
		return resolution(c, d)
	case "batch":
		return deletes(c, d)
	default:
		return creates(c, d)
	}
	return c, nil
}

func resolution(c Command, d Document) (Command, *apix.Error) {
	v, ok := d["decision"].(string)
	if !ok {
		return c, invalid("decision")
	}
	if !slices.Contains([]string{"accept", "reject", "correct", "timeout"}, v) {
		return c, Refusal(400, "Invalid review decision")
	}
	if _, ok := d["correction"].(Document); !ok && d["correction"] != nil {
		return c, invalid("correction")
	}
	if _, ok := d["current_veracity"].(float64); !ok && d["current_veracity"] != nil {
		return c, invalid("current_veracity")
	}
	if reason, exists := d["reason"]; exists {
		if _, ok := reason.(string); !ok {
			return c, invalid("reason")
		}
	}
	c.Value = v
	c.Fields = d
	return c, nil
}

func deletes(c Command, d Document) (Command, *apix.Error) {
	ids, ok := d["memory_ids"].([]any)
	if !ok || len(ids) > 100 {
		return c, invalid("memory_ids")
	}
	for _, v := range ids {
		id, ok := v.(string)
		if !ok {
			return c, invalid("memory_ids")
		}
		if !slices.Contains(c.IDs, id) {
			c.IDs = append(c.IDs, id)
		}
	}
	return c, nil
}

func creates(c Command, d Document) (Command, *apix.Error) {
	key := "memories"
	if c.Op == "single" {
		d = Document{key: []any{d}}
	}
	if c.Op == "import" {
		key = "items"
		if err := importHeader(c.Fields, d); err != nil {
			return c, err
		}
		if _, exists := d[key]; !exists {
			return c, nil
		}
	}
	list, ok := d[key].([]any)
	if !ok || len(list) > 100 {
		return c, invalid(key)
	}
	for _, v := range list {
		item, ok := v.(Document)
		if !ok {
			return c, invalid(key)
		}
		if c.Op == "import" {
			if err := artifact(item); err != nil {
				return c, err
			}
		} else if err := memory(item); err != nil {
			return c, err
		}
		c.Items = append(c.Items, item)
	}
	return c, nil
}

func memory(d Document) *apix.Error {
	if _, ok := d["content"].(string); !ok {
		return invalid("content")
	}
	if _, ok := d["category"]; !ok {
		d["category"] = "interesting"
	}
	cat, valid := d["category"].(string)
	if !valid || !slices.Contains(strings.Fields("interesting system manual workflow core hobbies lifestyle interests habits work skills learnings other auto"), cat) {
		return invalid("category")
	}
	if d["visibility"] == nil {
		d["visibility"] = "private"
	}
	if d["visibility"] != "private" && d["visibility"] != "public" {
		return invalid("visibility")
	}
	if _, exists := d["tags"]; !exists {
		d["tags"] = []any{}
	}
	tags, ok := d["tags"].([]any)
	if !ok {
		return invalid("tags")
	}
	for _, tag := range tags {
		if _, ok := tag.(string); !ok {
			return invalid("tags")
		}
	}
	return nil
}

func normalize(dst, d Document, keys string) *apix.Error {
	for key := range strings.FieldsSeq(keys) {
		if d[key] == nil {
			continue
		}
		v, ok := d[key].(string)
		if !ok {
			return invalid(key)
		}
		dst[key] = strings.TrimSpace(v)
	}
	return nil
}

func importHeader(dst, d Document) *apix.Error {
	dst["importer_version"] = "v1"
	if err := normalize(dst, d, "source_type import_run_id source_account_hash importer_version extractor_version"); err != nil {
		return err
	}
	if dst["source_type"] == nil || dst["source_type"] == "" || dst["importer_version"] == "" {
		return invalid("source_type")
	}
	return nil
}

func artifact(d Document) *apix.Error {
	if err := normalize(d, d, "external_id title snippet content content_hash client_device_id"); err != nil {
		return err
	}
	if meta, exists := d["metadata"]; exists {
		if _, ok := meta.(Document); !ok {
			return invalid("metadata")
		}
	}
	if d["occurred_at"] != nil {
		v, valid := d["occurred_at"].(string)
		if !valid {
			return invalid("occurred_at")
		}
		if _, err := time.Parse(time.RFC3339Nano, v); err != nil {
			return invalid("occurred_at")
		}
	}
	for k := range strings.FieldsSeq("external_id title snippet content content_hash") {
		if d[k] != nil && d[k] != "" {
			return nil
		}
	}
	return invalid("items")
}
