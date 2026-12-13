package reviewworktail

import (
	"encoding/json"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func needsBody(op Operation) bool {
	return slices.Contains([]Operation{Answer, AnswerV2, Loop, Correct, Stage, Scores, Create, Prepare, Accept, RetryAll, Intent, Import}, op)
}

func invalid(where, key string) error {
	return apix.Invalid(apix.Issue{Loc: []any{where, key}, Type: "value_error", Msg: "Invalid value"})
}

func bad(field string) error {
	return &apix.Error{Status: 400, Reason: "tail_bad_input", Detail: field + " must not be empty or whitespace"}
}

func (r route) decode(in apix.Input) (Request, error) {
	q := Request{Op: r.op, Limit: 100}
	if in.Header != nil {
		q.Key = in.Header("Idempotency-Key")
	}
	if err := q.path(r.pattern, in); err != nil {
		return q, err
	}
	if err := q.headers(in); err != nil {
		return q, err
	}
	if !needsBody(q.Op) {
		return q, nil
	}
	if q.Op == Accept && (len(in.Body) == 0 || string(in.Body) == "null") {
		return q, nil
	}
	if json.Unmarshal(in.Body, &q.Body) != nil || q.Body == nil || !q.valid() {
		return q, invalid("body", "request")
	}
	if q.Op == Loop {
		return q, q.loopPath()
	}
	return q, nil
}

func (q *Request) headers(in apix.Input) error {
	if q.Op == Drain && in.Query != nil {
		if v := in.Query("limit"); len(v) > 0 {
			n, err := strconv.Atoi(v[len(v)-1])
			if err != nil || n < 1 || n > 500 {
				return invalid("query", "limit")
			}
			q.Limit = n
		}
	}
	if (q.Op < Create || q.Op > Accept) && q.Op != Intent && q.Op != Import {
		return nil
	}
	if in.Header == nil {
		return invalid("header", "X-Account-Generation")
	}
	n, err := strconv.ParseInt(in.Header("X-Account-Generation"), 10, 64)
	if err != nil || n < 0 {
		return invalid("header", "X-Account-Generation")
	}
	q.Generation = n
	if q.Op == Drain || q.Op == Accept {
		return nil
	}
	bound := 512
	if q.Op >= Intent {
		bound = 256
	}
	if !length(q.Key, 1, bound) {
		return invalid("header", "Idempotency-Key")
	}
	if q.Op == Intent && strings.TrimSpace(q.Key) == "" {
		return bad("idempotency_key")
	}
	return nil
}

func (q *Request) loopPath() error {
	if _, err := time.Parse(time.DateOnly, q.Day); err != nil || strings.HasPrefix(q.Day, "0000") {
		return &apix.Error{Status: 422, Reason: apix.ReasonInvalidRequest, Detail: "invalid_open_loop_date"}
	}
	if !regexp.MustCompile("^(ol-[0-9a-f]{16}|task-[A-Za-z0-9_-]{1,64})$").MatchString(q.ID) {
		return &apix.Error{Status: 422, Reason: apix.ReasonInvalidRequest, Detail: "invalid_open_loop_card_id"}
	}
	return nil
}

func str(v any) string {
	s, ok := v.(string)
	if !ok {
		return ""
	}
	return s
}

func obj(v any) Document {
	d, ok := v.(Document)
	if !ok {
		return nil
	}
	return d
}

func length(v any, lo, hi int) bool {
	s, ok := v.(string)
	n := utf8.RuneCountInString(s)
	return ok && n >= lo && n <= hi
}

func number(v any, maxVal float64) bool { n, ok := v.(float64); return ok && n >= 0 && n <= maxVal }

func integer(v any, maxVal float64) bool {
	n, ok := v.(float64)
	return ok && number(v, maxVal) && float64(int64(n)) == n
}

func stable(v any) bool {
	return regexp.MustCompile("^[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}$").MatchString(str(v))
}

func only(d Document, keys string) bool {
	allowed := strings.Fields(keys)
	for k := range d {
		if !slices.Contains(allowed, k) {
			return false
		}
	}
	return true
}

func one(v any, options string) bool { return slices.Contains(strings.Fields(options), str(v)) }

func list(v any, lo, hi int, check func(Document) bool) bool {
	a, ok := v.([]any)
	if !ok || len(a) < lo || len(a) > hi {
		return false
	}
	for _, x := range a {
		if !check(obj(x)) {
			return false
		}
	}
	return true
}

func summary(d Document) bool {
	return only(d, "conversation_id action_item_index expected_description") && stable(d["conversation_id"]) && integer(d["action_item_index"], 1<<31) && length(d["expected_description"], 1, 4096)
}

func instant(v any) bool {
	if v == nil {
		return true
	}
	_, err := time.Parse(time.RFC3339Nano, str(v))
	return err == nil
}

func (q *Request) valid() bool {
	d := q.Body
	switch q.Op {
	case Answer, AnswerV2:
		return validAnswer(d, q.Op == AnswerV2)
	case Loop:
		return one(d["action"], "done remind drop")
	case Correct:
		return only(d, "text") && length(d["text"], 1, 2000) && strings.TrimSpace(str(d["text"])) != ""
	case Stage:
		return validStage(d)
	case Scores:
		return list(d["scores"], 0, 500, func(s Document) bool {
			return str(s["id"]) != "" && !strings.Contains(str(s["id"]), "/") && integer(s["relevance_score"], 1000)
		})
	case Create:
		return candidate(d)
	case Prepare:
		return summary(d)
	case Accept:
		return only(d, "summary_item") && (d["summary_item"] == nil || summary(obj(d["summary_item"])))
	case RetryAll:
		return length(d["idempotency_key"], 1, 200)
	case Intent:
		return intent(d)
	case Import:
		return only(d, "links") && list(d["links"], 0, 500, func(l Document) bool {
			return only(l, "task_id goal_id") && stable(l["task_id"]) && stable(l["goal_id"])
		})
	case Items, ItemsV2, Undo, Redo, Page, Entities, Clear, Delete, Promote, PromoteID, Drain, Pending, Retry, Detail:
		return true
	}
	return false
}

func validStage(d Document) bool {
	for _, key := range []string{"priority", "metadata", "category", "source"} {
		if d[key] != nil {
			if _, ok := d[key].(string); !ok {
				return false
			}
		}
	}
	if !instant(d["due_at"]) {
		if _, err := time.Parse("2006-01-02T15:04:05", str(d["due_at"])); err != nil {
			return false
		}
	}
	return length(d["description"], 1, 5000) && (d["relevance_score"] == nil || integer(d["relevance_score"], 1000))
}

func intent(d Document) bool {
	if d["origin"] == "task" {
		return only(d, "origin task_id title objective") && stable(d["task_id"]) && (d["title"] == nil || length(d["title"], 0, 256)) && (d["objective"] == nil || length(d["objective"], 0, 2048))
	}
	return d["origin"] == "goal" && only(d, "origin goal_id title objective anchor_task_description") && stable(d["goal_id"]) && length(d["title"], 1, 256) && length(d["objective"], 1, 2048) && length(d["anchor_task_description"], 1, 2000)
}

func validAnswer(d Document, v2 bool) bool {
	keys := "speaker task same_person spelling"
	if v2 {
		keys += " agent_proposal"
	}
	if !only(d, keys+" not_sure") {
		return false
	}
	n := 0
	if v, ok := d["not_sure"]; ok {
		if _, ok := v.(bool); !ok {
			return false
		}
		if v == true {
			n++
		}
	}
	for k := range strings.FieldsSeq(keys) {
		if d[k] != nil {
			n++
			if !arm(k, obj(d[k])) {
				return false
			}
		}
	}
	return n == 1
}

func arm(k string, a Document) bool {
	switch k {
	case "speaker":
		return speaker(a)
	case "same_person":
		return only(a, "decision") && one(a["decision"], "yes no not_sure")
	case "agent_proposal":
		return only(a, "decision") && one(a["decision"], "accept dismiss")
	case "spelling":
		return only(a, "value") && length(a["value"], 1, 200)
	default:
		return only(a, "decision dismiss_reason edited_description due_at workstream_id") && one(a["decision"], "accept dismiss") && instant(a["due_at"]) && (a["dismiss_reason"] == nil || one(a["dismiss_reason"], "already_done not_mine not_useful")) && (a["edited_description"] == nil || length(a["edited_description"], 1, 4096)) && (a["workstream_id"] == nil || length(a["workstream_id"], 1, 128))
	}
}

func speaker(a Document) bool {
	if !only(a, "person_id new_person_name is_me") {
		return false
	}
	n := 0
	if v, exists := a["is_me"]; exists {
		if _, ok := v.(bool); !ok {
			return false
		}
		if v == true {
			n++
		}
	}
	if a["person_id"] != nil {
		if !length(a["person_id"], 1, 128) {
			return false
		}
		n++
	}
	if a["new_person_name"] != nil {
		if !length(a["new_person_name"], 2, 40) {
			return false
		}
		n++
	}
	return n == 1
}

func evidence(d Document) bool {
	return validEvidence(d) && stable(d["id"]) && one(d["kind"], "conversation memory_item workstream_event artifact chat_message local_screen external") && (d["scope"] == "canonical" || d["scope"] == "device_local" && stable(d["device_id"])) && only(d, "kind id version scope device_id excerpt_hash transcript_segment_ids start_seconds end_seconds")
}

func task(d Document) bool {
	return only(d, "description owner due due_at due_confidence priority recurrence_rule recurrence_parent_id") && length(d["description"], 1, 4096) && taskValues(d)
}

func candidate(d Document) bool {
	const fields = "subject_kind proposed_action capture_confidence ownership_confidence goal_id workstream_id evidence_refs source_surface compatibility reminder_origin "
	if !annotation(d) || !number(d["capture_confidence"], 1) || !number(d["ownership_confidence"], 1) || !length(d["source_surface"], 1, 64) || !list(d["evidence_refs"], 1, 20, evidence) {
		return false
	}
	for _, k := range []string{"goal_id", "workstream_id"} {
		if d[k] != nil && !stable(d[k]) {
			return false
		}
	}
	if d["subject_kind"] == "workstream" {
		p := obj(d["workstream_proposal"])
		return only(d, fields+"workstream_proposal") && d["proposed_action"] == "create" && only(p, "title objective anchor_task") && length(p["title"], 1, 256) && length(p["objective"], 1, 2048) && task(obj(p["anchor_task"]))
	}
	if d["subject_kind"] != "task" {
		return false
	}
	change := obj(d["task_change"])
	if d["proposed_action"] == "create" {
		return only(d, fields+"task_change") && task(change)
	}
	return only(d, fields+"task_change task_id") && stable(d["task_id"]) && mutation(str(d["proposed_action"]), change)
}

func mutation(action string, d Document) bool {
	if len(d) == 0 || !only(d, "description status owner due due_at due_confidence priority recurrence_rule recurrence_parent_id superseded_by") || !taskValues(d) {
		return false
	}
	switch action {
	case "update":
		return true
	case "complete":
		return d["status"] == "completed"
	case "cancel":
		return d["status"] == "cancelled"
	case "supersede":
		return d["status"] == "superseded" && stable(d["superseded_by"])
	}
	return false
}

func (q *Request) path(pattern string, in apix.Input) error {
	for part := range strings.SplitSeq(pattern, "/") {
		if !strings.HasPrefix(part, "{") {
			continue
		}
		name := strings.Trim(part, "{}")
		id := in.Path(name)
		if name == "workstream_id" {
			id = strings.TrimSpace(id)
			if id == "" {
				return bad(name)
			}
		}
		if id == "" || strings.Contains(id, "/") || id == "." || id == ".." {
			return invalid("path", name)
		}
		if name == "date" {
			q.Day = id
		} else {
			q.ID = id
		}
	}
	return nil
}
