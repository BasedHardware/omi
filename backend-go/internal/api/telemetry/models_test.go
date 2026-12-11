package telemetry

import (
	"encoding/json"
	"os"
	"strconv"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type modelVector struct {
	Body     json.RawMessage `json:"body"`
	Issues   []issue         `json:"issues"`
	Accepted json.RawMessage `json:"accepted"`
}

type modelVectors struct {
	Feedback  []modelVector `json:"feedback"`
	CSAT      []modelVector `json:"csat"`
	Dismiss   []modelVector `json:"dismiss"`
	Create    []modelVector `json:"create"`
	Update    []modelVector `json:"update"`
	Documents []struct {
		Doc   map[string]any  `json:"doc"`
		DocID string          `json:"doc_id"`
		Wire  json.RawMessage `json:"wire"`
	} `json:"documents"`
}

func loadModelVectors(t *testing.T) modelVectors {
	t.Helper()
	raw, err := os.ReadFile("testdata/models.json")
	if err != nil {
		t.Fatalf("read vectors: %v", err)
	}
	var out modelVectors
	if err := json.Unmarshal(raw, &out); err != nil {
		t.Fatalf("decode vectors: %v", err)
	}
	return out
}

// checkIssues compares a decoder's refusal with the issues pydantic reported for the same
// body. It returns true when the body was refused. A body that is not an object is
// "model_type" to the model and "model_attributes_type" (or "missing" for null) to FastAPI,
// which is what the decoder answers; both are located at the body.
func checkIssues(t *testing.T, v modelVector, refused *apix.Error) bool {
	t.Helper()
	if refused == nil {
		if len(v.Issues) != 0 {
			t.Fatalf("body %s: accepted, Python refuses with %v", v.Body, v.Issues)
		}
		return false
	}
	if len(v.Issues) == 0 {
		t.Fatalf("body %s: refused with %s, Python accepts", v.Body, plainJSON(t, refused.Detail))
	}
	got, _ := issuesOf(t, map[string]any{"detail": refused.Detail})
	if len(v.Issues) == 1 && v.Issues[0].Type == "model_type" && len(v.Issues[0].Loc) == 1 {
		if len(got) != 1 || len(got[0].Loc) != 1 {
			t.Fatalf("body %s: got %v, want one issue at the body", v.Body, got)
		}
		return true
	}
	if plainJSON(t, got) != plainJSON(t, v.Issues) {
		t.Fatalf("body %s:\n got %s\nwant %s", v.Body, plainJSON(t, got), plainJSON(t, v.Issues))
	}
	return true
}

func optionalText(text string) any {
	if text == "" {
		return nil
	}
	return text
}

// TestFeedbackDecoderMatchesThePydanticModel replays every feedback body of
// testdata/models.json: the same bodies are refused with the same issue types and
// locations, and an accepted body normalizes to the same fields.
func TestFeedbackDecoderMatchesThePydanticModel(t *testing.T) {
	t.Parallel()
	u := &unit{ports: (&recorder{}).ports(), clock: fixedClock()}
	for _, v := range loadModelVectors(t).Feedback {
		req, refused := u.decodeFeedback(apix.Input{Body: v.Body, Header: func(string) string { return "" }})
		if checkIssues(t, v, refused) {
			continue
		}
		var want map[string]any
		if err := json.Unmarshal(v.Accepted, &want); err != nil {
			t.Fatalf("decode accepted: %v", err)
		}
		r := req.body
		got := map[string]any{
			"schema_version": "mobile_feedback.v1", "feedback_id": r.FeedbackID, "kind": r.Kind,
			"target_kind": optionalText(r.TargetKind), "target_id": r.TargetID, "value": r.Value,
			"reason": optionalText(r.Reason), "comment": optionalText(r.Comment), "app_version": optionalText(r.AppVersion),
			"app_build": optionalText(r.AppBuild), "platform": optionalText(r.Platform),
			"client_app_namespace": optionalText(r.ClientAppNamespace),
			"client_app_profile":   optionalText(r.ClientAppProfile), "correlation_id": optionalText(r.CorrelationID),
		}
		// An empty comment and no comment are the same to every consumer of the request.
		if want["comment"] == "" {
			want["comment"] = nil
		}
		if plainJSON(t, got) != plainJSON(t, want) {
			t.Fatalf("body %s:\n got %s\nwant %s", v.Body, plainJSON(t, got), plainJSON(t, want))
		}
	}
}

// TestCSATDecoderMatchesThePydanticModel replays the CSAT rating bodies. A body the model
// accepts but the route's own checks refuse (a score outside 1 to 5) is a 400 here.
func TestCSATDecoderMatchesThePydanticModel(t *testing.T) {
	t.Parallel()
	u := &unit{ports: (&recorder{}).ports(), clock: fixedClock()}
	for _, v := range loadModelVectors(t).CSAT {
		req, refused := u.decodeCSATRating(apix.Input{Body: v.Body})
		var want struct {
			Platform   string      `json:"platform"`
			AppVersion string      `json:"app_version"`
			Score      json.Number `json:"score"`
			Comment    *string     `json:"comment"`
			Revision   int64       `json:"revision"`
		}
		if len(v.Accepted) > 0 {
			if err := json.Unmarshal(v.Accepted, &want); err != nil {
				t.Fatalf("decode accepted: %v", err)
			}
		}
		if refused != nil && refused.Status == 400 {
			score, err := strconv.ParseInt(want.Score.String(), 10, 64)
			if len(v.Issues) != 0 || (err == nil && score >= 1 && score <= 5) {
				t.Fatalf("body %s: refused by the route checks, Python accepts score %s", v.Body, want.Score)
			}
			continue
		}
		if checkIssues(t, v, refused) {
			continue
		}
		r := req.body
		if r.Platform != want.Platform || r.AppVersion != want.AppVersion || strconv.FormatInt(r.Score, 10) != want.Score.String() ||
			r.Revision != want.Revision || (want.Comment == nil) != (r.Comment == "") {
			t.Fatalf("body %s: got %+v, want %+v", v.Body, r, want)
		}
	}
}

// TestDismissDecoderMatchesThePydanticModel replays the dismissal bodies.
func TestDismissDecoderMatchesThePydanticModel(t *testing.T) {
	t.Parallel()
	u := &unit{ports: (&recorder{}).ports(), clock: fixedClock()}
	for _, v := range loadModelVectors(t).Dismiss {
		req, refused := u.decodeDismiss(apix.Input{Body: v.Body, Path: func(string) string { return "a-1" }})
		if checkIssues(t, v, refused) {
			continue
		}
		var want struct {
			Clicked bool `json:"cta_clicked"`
		}
		if err := json.Unmarshal(v.Accepted, &want); err != nil {
			t.Fatalf("decode accepted: %v", err)
		}
		if req.ctaClicked != want.Clicked {
			t.Fatalf("body %s: got %v, want %v", v.Body, req.ctaClicked, want.Clicked)
		}
	}
}

// stamped rewrites instants as the vectors write them ({"$ts": ISO text in UTC}).
func stamped(value any) any {
	switch v := value.(type) {
	case time.Time:
		return map[string]any{"$ts": v.UTC().Format("2006-01-02T15:04:05.999999-07:00")}
	case map[string]any:
		out := make(map[string]any, len(v))
		for key, item := range v {
			out[key] = stamped(item)
		}
		return out
	case []any:
		out := make([]any, len(v))
		for index, item := range v {
			out[index] = stamped(item)
		}
		return out
	}
	return value
}

// sameInstants compares two documents after reading every {"$ts"} as an instant, so two
// spellings of one instant are equal.
func sameInstants(t *testing.T, got, want any) bool {
	t.Helper()
	return plainJSON(t, instants(t, got)) == plainJSON(t, instants(t, want))
}

func instants(t *testing.T, value any) any {
	t.Helper()
	var generic any
	if err := json.Unmarshal([]byte(plainJSON(t, value)), &generic); err != nil {
		t.Fatalf("decode: %v", err)
	}
	var walk func(any) any
	walk = func(node any) any {
		switch v := node.(type) {
		case map[string]any:
			if text, ok := v["$ts"].(string); ok && len(v) == 1 {
				at, err := time.Parse(time.RFC3339Nano, text)
				if err != nil {
					t.Fatalf("instant %q: %v", text, err)
				}
				return at.UTC().UnixMicro()
			}
			for key, item := range v {
				v[key] = walk(item)
			}
		case []any:
			for index, item := range v {
				v[index] = walk(item)
			}
		}
		return node
	}
	return walk(generic)
}

// TestCreateDecoderMatchesThePydanticModel replays the create bodies: refusals carry the
// same issues, and an accepted body yields the announcement Python would return (the wire
// form) and store (to_dict), created at the fixed test instant.
func TestCreateDecoderMatchesThePydanticModel(t *testing.T) {
	t.Parallel()
	u := &unit{ports: (&recorder{}).ports(), clock: fixedClock()}
	for _, v := range loadModelVectors(t).Create {
		req, refused := u.decodeCreate(apix.Input{Body: v.Body})
		var body map[string]any
		if json.Unmarshal(v.Body, &body) == nil && body["id"] == "" && len(v.Issues) == 0 {
			// Python accepts a blank id and then fails in the store; Go refuses it (DESIGN.md, T12).
			if refused == nil || refused.Status != 422 {
				t.Fatalf("blank id: got %v, want a 422", refused)
			}
			continue
		}
		if checkIssues(t, v, refused) {
			continue
		}
		var want struct {
			Wire   any `json:"wire"`
			Stored any `json:"stored"`
		}
		if err := json.Unmarshal(v.Accepted, &want); err != nil {
			t.Fatalf("decode accepted: %v", err)
		}
		if got := rules.AnnouncementWire(req.announcement); plainJSON(t, got) != plainJSON(t, want.Wire) {
			t.Fatalf("body %s: wire\n got %s\nwant %s", v.Body, plainJSON(t, got), plainJSON(t, want.Wire))
		}
		if got := stamped(rules.AnnouncementStored(req.announcement)); !sameInstants(t, got, want.Stored) {
			t.Fatalf("body %s: stored\n got %s\nwant %s", v.Body, plainJSON(t, got), plainJSON(t, want.Stored))
		}
	}
}

// TestUpdateDecoderMatchesThePydanticModel replays the update bodies: the stored fields an
// accepted body changes are exactly Python's updates dict.
func TestUpdateDecoderMatchesThePydanticModel(t *testing.T) {
	t.Parallel()
	for _, v := range loadModelVectors(t).Update {
		req, refused := decodeUpdate(apix.Input{Body: v.Body, Path: func(string) string { return "a-1" }})
		if checkIssues(t, v, refused) {
			continue
		}
		var want any
		if err := json.Unmarshal(v.Accepted, &want); err != nil {
			t.Fatalf("decode accepted: %v", err)
		}
		if got := stamped(req.fields); !sameInstants(t, got, want) {
			t.Fatalf("body %s:\n got %s\nwant %s", v.Body, plainJSON(t, got), plainJSON(t, want))
		}
	}
}

// storeValue turns a vector document into the values the document store returns: integers
// as int64, other numbers as float64, {"$ts"} as a timestamp.
func storeValue(t *testing.T, value any) any {
	t.Helper()
	switch v := value.(type) {
	case json.Number:
		if rules.IsIntegerLiteral(v) {
			if out, err := strconv.ParseInt(v.String(), 10, 64); err == nil {
				return out
			}
		}
		out, err := strconv.ParseFloat(v.String(), 64)
		if err != nil {
			t.Fatalf("number %s: %v", v, err)
		}
		return out
	case map[string]any:
		if text, ok := v["$ts"].(string); ok && len(v) == 1 {
			at, err := time.Parse(time.RFC3339Nano, text)
			if err != nil {
				t.Fatalf("instant %q: %v", text, err)
			}
			return at
		}
		out := make(map[string]any, len(v))
		for key, item := range v {
			out[key] = storeValue(t, item)
		}
		return out
	case []any:
		out := make([]any, len(v))
		for index, item := range v {
			out[index] = storeValue(t, item)
		}
		return out
	}
	return value
}

// TestStoredAnnouncementsSerializeAsThePythonModel replays hand-edited and well-formed
// stored documents through AnnouncementFromDoc and the wire encoder: each must serialize
// exactly as Announcement.from_dict(...).model_dump(mode="json") does.
func TestStoredAnnouncementsSerializeAsThePythonModel(t *testing.T) {
	t.Parallel()
	raw, err := os.ReadFile("testdata/models.json")
	if err != nil {
		t.Fatalf("read vectors: %v", err)
	}
	var vectors struct {
		Documents []struct {
			Doc   json.RawMessage `json:"doc"`
			DocID string          `json:"doc_id"`
			Wire  any             `json:"wire"`
		} `json:"documents"`
	}
	if err := json.Unmarshal(raw, &vectors); err != nil {
		t.Fatalf("decode vectors: %v", err)
	}
	for _, v := range vectors.Documents {
		value, _, ok := decodeJSON(v.Doc)
		if !ok {
			t.Fatalf("document %s is not JSON", v.DocID)
		}
		doc := as[map[string]any](storeValue(t, value))
		got, parsed := rules.AnnouncementFromDoc(doc, v.DocID)
		if !parsed {
			t.Fatalf("document %s: skipped, Python serves it", v.DocID)
		}
		if plainJSON(t, rules.AnnouncementWire(got)) != plainJSON(t, v.Wire) {
			t.Fatalf("document %s:\n got %s\nwant %s", v.DocID, plainJSON(t, rules.AnnouncementWire(got)), plainJSON(t, v.Wire))
		}
	}
}
