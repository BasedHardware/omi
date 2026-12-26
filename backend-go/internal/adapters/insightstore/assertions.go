package insightstore

import (
	"maps"
	"slices"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"

	"golang.org/x/text/cases"
)

const (
	assertionV1 = "canonical_memory_graph_assertion.v1"
	assertionV2 = "canonical_memory_graph_assertion.v2"
)

type record = map[string]any

type assertion struct {
	id, memory, subjectID, predicate string
	sequence                         int64
	nodes, edges                     []record
}

func textField(row record, key string) string {
	if value, ok := row[key].(string); ok {
		return value
	}
	return ""
}

func docField(row record, key string) record {
	if value, ok := row[key].(map[string]any); ok {
		return value
	}
	return nil
}

func stringValues(raw any) []string {
	items, ok := raw.([]any)
	if !ok {
		return nil
	}
	values := make(map[string]bool, len(items))
	for _, item := range items {
		if v, ok := item.(string); ok && strings.TrimSpace(v) != "" {
			values[strings.TrimSpace(v)] = true
		}
	}
	return slices.Sorted(maps.Keys(values))
}

func restricted(raw any) bool {
	for _, label := range stringValues(raw) {
		switch cases.Fold().String(label) {
		case "credential", "secret", "financial", "health", "intimate", "minor", "minors",
			"workplace_confidential", "identity_authentication":
			return true
		}
	}
	return false
}

func activeItem(item record, uid, id string) bool {
	return item["uid"] == uid && item["memory_id"] == id && item["status"] == "active" &&
		item["tier"] == "long_term" && item["processing_state"] == "processed"
}

func assertionMatches(item, stored record, uid, id, schema string, args record) bool {
	source := item["source_state"]
	if !activeItem(item, uid, id) || (source != "active" && source != "missing") ||
		item["graph_ready"] != true || restricted(item["sensitivity_labels"]) ||
		docField(item, "promotion")["user_review"] == false {
		return false
	}
	for _, pair := range [][2]string{
		{"graph_assertion_id", "assertion_id"}, {"graph_plan_hash", "graph_plan_hash"},
		{"item_revision", "item_revision"}, {"content_hash", "content_hash"},
		{"ledger_commit_id", "commit_id"}, {"ledger_sequence", "commit_sequence"},
		{"subject_entity_id", "subject_entity_id"}, {"predicate", "predicate"},
	} {
		if !sameScalar(item[pair[0]], stored[pair[1]]) {
			return false
		}
	}
	evidence, valid := stored["evidence_ids"].([]any)
	if !valid || slices.ContainsFunc(evidence, func(v any) bool { _, ok := v.(string); return !ok }) {
		return false
	}
	want := stringValues(evidence)
	return len(want) != 0 && slices.Equal(want, evidenceIDs(item)) &&
		(schema == assertionV2 || sameJSON(item["arguments"], args))
}

func evidenceIDs(item record) []string {
	values, ok := item["evidence"].([]any)
	if !ok {
		return nil
	}
	ids := make(map[string]bool, len(values))
	for _, value := range values {
		if evidence, ok := value.(map[string]any); ok {
			if id := textField(evidence, "evidence_id"); id != "" {
				ids[id] = true
			}
		}
	}
	return slices.Sorted(maps.Keys(ids))
}

func parseAssertion(stored, item record, uid, id string) (assertion, bool) {
	a := assertion{
		id: textField(stored, "assertion_id"), memory: id,
		subjectID: textField(stored, "subject_entity_id"), predicate: textField(stored, "predicate"),
	}
	sequence, seqOK := stored["commit_sequence"].(int64)
	itemRevision, revOK := stored["item_revision"].(int64)
	a.sequence = sequence
	args, argsOK := graphArgs(docField(stored, "arguments"))
	schema := textField(stored, "schema_version")
	if _, exists := stored["schema_version"]; !exists {
		schema = assertionV1
	}
	status, hasStatus := stored["status"]
	_, created := stored["created_at"].(time.Time)
	if !created || !argsOK || !seqOK || !revOK || stored["uid"] != uid || stored["memory_id"] != id ||
		(hasStatus && status != "active") || a.sequence < 1 || itemRevision < 1 ||
		!assertionTextValid(stored) || !assertionMatches(item, stored, uid, id, schema, args) {
		return assertion{}, false
	}
	return materializeAssertion(a, schema, args, stored)
}

func assertionTextValid(stored record) bool {
	for _, name := range []string{"assertion_id", "subject_entity_id", "predicate", "content_hash", "graph_plan_hash", "commit_id"} {
		value := textField(stored, name)
		if value == "" || strings.TrimSpace(value) != value {
			return false
		}
	}
	return utf8.RuneCountInString(textField(stored, "subject_entity_id")) <= 200 &&
		utf8.RuneCountInString(textField(stored, "predicate")) <= 64
}

func materializeAssertion(a assertion, schema string, args, stored record) (assertion, bool) {
	plan := record{"subject_entity_id": a.subjectID, "predicate": a.predicate, "arguments": args}
	switch schema {
	case assertionV1:
		plan["schema_version"] = "canonical_memory_graph_plan.v1"
		if len(args) == 0 || !a.materializeV1(args) {
			return assertion{}, false
		}
	case assertionV2:
		plan["schema_version"] = "canonical_memory_graph_plan.v2"
		if !a.materializeV2(plan, args, stored) {
			return assertion{}, false
		}
	default:
		return assertion{}, false
	}
	return a, contractID("canonical-promotion-graph-plan", plan) == stored["graph_plan_hash"]
}

func graphArgs(raw record) (record, bool) {
	if raw == nil || len(raw) > 16 {
		return nil, false
	}
	result := make(record, len(raw))
	for key, value := range raw {
		key = strings.TrimSpace(key)
		if _, exists := result[key]; exists || key == "" || !validArgument(value, 1) || utf8.RuneCountInString(key) > 64 {
			return nil, false
		}
		result[key] = value
	}
	data, err := canonicalJSON(result)
	return result, err == nil && len(data) <= 8192
}

func validArgument(value any, depth int) bool {
	switch v := value.(type) {
	case record:
		if depth > 8 {
			return false
		}
		for key, child := range v {
			if utf8.RuneCountInString(key) > 64 || !validArgument(child, depth+1) {
				return false
			}
		}
	case []any:
		if depth > 8 {
			return false
		}
		for _, child := range v {
			if !validArgument(child, depth+1) {
				return false
			}
		}
	}
	return true
}

func entityID(label string) string {
	key := cases.Fold().String(strings.Join(strings.Fields(label), " "))
	switch {
	case key == "":
		return ""
	case key == "user" || strings.HasPrefix(key, "ent_"):
		return key
	default:
		return "ent_" + contractID("canonical-graph-entity", record{"label": key})[:20]
	}
}

func assertionNode(id, label, kind, memory string) record {
	return record{"id": id, "label": label, "node_type": kind, "aliases": []any{}, "memory_ids": []any{memory}}
}

func assertionEdge(source, target, label, memory string) record {
	return record{"source_id": source, "target_id": target, "label": label, "memory_ids": []any{memory}}
}

func (a *assertion) materializeV1(args record) bool {
	nodes := map[string]record{a.subjectID: assertionNode(a.subjectID, a.subjectID, "entity", a.memory)}
	for _, slot := range slices.Sorted(maps.Keys(args)) {
		label, target := argumentTarget(slot, args[slot])
		if target == "" {
			return false
		}
		if nodes[target] == nil {
			nodes[target] = assertionNode(target, label, "entity", a.memory)
		}
		relation := a.predicate
		if len(args) > 1 {
			relation += ":" + slot
		}
		a.edges = append(a.edges, assertionEdge(a.subjectID, target, relation, a.memory))
	}
	a.nodes = slices.Collect(maps.Values(nodes))
	return true
}

func argumentTarget(slot string, value any) (string, string) {
	if object, ok := value.(record); ok {
		for _, key := range []string{"label", "value", "entity_id"} {
			if raw := object[key]; pyvalue.Truthy(raw) {
				slot = pythonText(raw)
				break
			}
		}
		if id := object["entity_id"]; pyvalue.Truthy(id) {
			return slot, pythonText(id)
		}
		return slot, entityID(slot)
	}
	label := pythonText(value)
	return label, entityID(label)
}

func pythonText(value any) string {
	switch v := value.(type) {
	case string:
		return v
	case int64:
		return strconv.FormatInt(v, 10)
	case float64:
		return pyvalue.Float(v)
	case bool:
		if v {
			return "True"
		}
		return "False"
	case nil:
		return "None"
	case []any:
		values := make([]string, len(v))
		for i, value := range v {
			values[i] = pythonRepr(value)
		}
		return "[" + strings.Join(values, ", ") + "]"
	case record:
		values := make([]string, 0, len(v))
		for _, key := range slices.Sorted(maps.Keys(v)) {
			values = append(values, pythonRepr(key)+": "+pythonRepr(v[key]))
		}
		return "{" + strings.Join(values, ", ") + "}"
	default:
		return ""
	}
}

func pythonRepr(value any) string {
	if text, ok := value.(string); ok {
		quote := "'"
		if strings.Contains(text, "'") && !strings.Contains(text, `"`) {
			quote = `"`
		}
		escaped := strings.NewReplacer(`\`, `\\`, quote, `\`+quote, "\n", `\n`, "\r", `\r`, "\t", `\t`).Replace(text)
		return quote + escaped + quote
	}
	return pythonText(value)
}

type endpoint struct{ id, label, kind string }

func parseEndpoint(raw record) (endpoint, bool) {
	label := strings.Join(strings.Fields(textField(raw, "label")), " ")
	id := entityID(label)
	kind := textField(raw, "node_type")
	storedID, typed := raw["entity_id"].(string)
	_, present := raw["entity_id"]
	if (present && !typed) || id == "" || utf8.RuneCountInString(label) > 200 || (storedID != "" && storedID != id) {
		return endpoint{}, false
	}
	switch kind {
	case "person", "place", "organization", "thing", "concept":
		return endpoint{id, label, kind}, true
	default:
		return endpoint{}, false
	}
}

func (e endpoint) plan() record {
	return record{"entity_id": e.id, "label": e.label, "node_type": e.kind}
}

func (a *assertion) materializeV2(plan, args, stored record) bool {
	subject, subOK := parseEndpoint(docField(stored, "subject"))
	object, objOK := parseEndpoint(docField(stored, "object"))
	rawQualifiers := docField(stored, "qualifiers")
	if _, exists := stored["qualifiers"]; !exists {
		rawQualifiers = record{}
	}
	qualifiers, qualOK := graphArgs(rawQualifiers)
	if !subOK || !objOK || !qualOK || subject.id != a.subjectID || subject.id == object.id ||
		(len(args) != 0 && !sameJSON(args, qualifiers)) {
		return false
	}
	plan["arguments"], plan["qualifiers"] = qualifiers, qualifiers
	plan["subject"], plan["object"] = subject.plan(), object.plan()
	a.nodes = []record{assertionNode(subject.id, subject.label, subject.kind, a.memory), assertionNode(object.id, object.label, object.kind, a.memory)}
	a.edges = []record{assertionEdge(subject.id, object.id, a.predicate, a.memory)}
	return true
}

func sameScalar(left, right any) bool {
	switch v := right.(type) {
	case string:
		return left == v
	case int64:
		return left == v
	default:
		return false
	}
}

func sameJSON(left, right any) bool {
	a, errA := canonicalJSON(left)
	b, errB := canonicalJSON(right)
	return errA == nil && errB == nil && string(a) == string(b)
}
