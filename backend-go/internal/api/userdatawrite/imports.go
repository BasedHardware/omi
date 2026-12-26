package userdatawrite

import (
	"bytes"
	"encoding/json"
	"fmt"
	"math"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// ImportUnit admits evidence without mounting product memory mutations.
func ImportUnit(s Store) apix.Unit {
	d := definition{"POST", "/v3/memory-imports/batch", "import", "memory_imports:batch", 60, true}
	policy := d.policy()
	policy.AuthActivity = apix.AuthWithActivityHooks
	policy.JSONBody = true
	policy.Headers = []string{"X-App-Platform", "User-Agent", "X-App-Build", "X-App-Version"}
	return apix.Unit{Name: "memory-imports", Reasons: []apix.Reason{"userdata_refused"}, Routes: []apix.Route{{Method: d.method, Pattern: d.path, Policy: policy, Handle: handler(s, d.op)}}}
}

func importStrings(dst, src Document, keys string, path []any) []apix.Issue {
	var issues []apix.Issue
	for key := range strings.FieldsSeq(keys) {
		v, present := src[key]
		if !present || v == nil && key != "source_type" && key != "importer_version" {
			continue
		}
		value, ok := v.(string)
		if !ok {
			issues = append(issues, apix.Issue{Type: "string_type", Loc: append(path, key), Msg: "Input should be a valid string", Input: v})
			continue
		}
		if value = strings.TrimSpace(value); value != "" {
			dst[key] = value
		} else {
			dst[key] = nil
		}
	}
	return issues
}

func importValue(path []any, d Document, message string) apix.Issue {
	return apix.Issue{Type: "value_error", Loc: path, Msg: "Value error, " + message, Input: d, Context: Document{"error": Document{}}}
}

func decodeImport(c Command, d Document) (Command, *apix.Error) {
	c.Fields["importer_version"] = "v1"
	root := []any{"body"}
	var issues []apix.Issue
	if _, ok := d["source_type"]; !ok {
		issues = append(issues, apix.Issue{Type: "missing", Loc: []any{"body", "source_type"}, Msg: "Field required", Input: d})
	}
	issues = append(issues, importStrings(c.Fields, d, "source_type import_run_id source_account_hash importer_version extractor_version", root)...)
	raw, present := d["items"]
	list, ok := raw.([]any)
	switch {
	case present && !ok:
		issues = append(issues, apix.Issue{Type: "list_type", Loc: []any{"body", "items"}, Msg: "Input should be a valid list", Input: raw})
	case len(list) > 100:
		issues = append(issues, apix.Issue{Type: "too_long", Loc: []any{"body", "items"}, Input: raw, Msg: fmt.Sprintf("List should have at most 100 items after validation, not %d", len(list)), Context: Document{"field_type": "List", "max_length": 100, "actual_length": len(list)}})
	default:
		for i, v := range list {
			item, errs := decodeArtifact(i, v)
			issues = append(issues, errs...)
			c.Items = append(c.Items, item)
		}
	}
	if len(issues) > 0 {
		return c, apix.Invalid(issues...)
	}
	if c.Fields["source_type"] == nil {
		return c, apix.Invalid(importValue(root, d, "source_type is required"))
	}
	return c, nil
}

func decodeArtifact(i int, v any) (Document, []apix.Issue) {
	path := []any{"body", "items", i}
	d, ok := v.(Document)
	if !ok {
		return nil, []apix.Issue{{Type: "model_attributes_type", Loc: path, Msg: "Input should be a valid dictionary or object to extract fields from", Input: v}}
	}
	item := Document{}
	issues := importStrings(item, d, "external_id", path)
	if stamp := d["occurred_at"]; stamp != nil {
		value, valid := importDate(stamp)
		if !valid {
			issues = append(issues, dateIssue(append(path, "occurred_at"), stamp))
		} else {
			item["occurred_at"] = value
		}
	}
	issues = append(issues, importStrings(item, d, "title snippet content content_hash", path)...)
	if meta, exists := d["metadata"]; exists {
		if _, valid := meta.(Document); !valid {
			issues = append(issues, apix.Issue{Type: "dict_type", Loc: append(path, "metadata"), Msg: "Input should be a valid dictionary", Input: meta})
		} else {
			item["metadata"] = meta
		}
	}
	issues = append(issues, importStrings(item, d, "client_device_id", path)...)
	for key := range strings.FieldsSeq("external_id title snippet content content_hash") {
		if item[key] != nil {
			return item, issues
		}
	}
	if len(issues) == 0 {
		issues = append(issues, importValue(path, d, "import artifact requires external_id, content_hash, or textual content"))
	}
	return item, issues
}

func dateIssue(path []any, raw any) apix.Issue {
	s, text := raw.(string)
	if n, ok := raw.(json.Number); ok {
		s = n.String()
	} else if !text {
		return apix.Issue{Type: "datetime_type", Loc: path, Msg: "Input should be a valid datetime", Input: raw}
	}
	detail := invalidDate(s)
	kind, msg := "datetime_from_date_parsing", "Input should be a valid datetime or date, "
	if !text || detail == "year 0 is out of range" {
		kind, msg = "datetime_parsing", "Input should be a valid datetime, "
	}
	return apix.Issue{Type: kind, Loc: path, Msg: msg + detail, Input: raw, Context: Document{"error": detail}}
}

func invalidDate(s string) string {
	if stamp, err := strconv.ParseFloat(s, 64); err == nil {
		if stamp >= 253402300800000 {
			return "dates after 9999 are not supported as unix timestamps"
		}
		if stamp < -62167219200000 {
			return "dates before 0000 are not supported as unix timestamps"
		}
		return "year 0 is out of range"
	}
	if len(s) < 10 {
		return "input is too short"
	}
	if strings.Trim(s[:4], "0123456789") != "" {
		return "invalid character in year"
	}
	if s[4] != '-' || s[7] != '-' {
		return "invalid date separator, expected `-`"
	}
	if strings.Trim(s[5:7], "0123456789") != "" {
		return "invalid character in month"
	}
	if strings.Trim(s[8:10], "0123456789") != "" {
		return "invalid character in day"
	}
	if s[5:7] < "01" || s[5:7] > "12" {
		return "month value is outside expected range of 1-12"
	}
	if stamp, err := time.Parse(time.DateOnly, s[:10]); err != nil {
		return "day value is outside expected range"
	} else if stamp.Year() == 0 {
		return "year 0 is out of range"
	}
	return "unexpected extra characters at the end of the input"
}

func importDate(raw any) (string, bool) {
	v, ok := raw.(string)
	if n, number := raw.(json.Number); number {
		v = n.String()
	} else if !ok {
		return "", false
	}
	if seconds, err := strconv.ParseFloat(v, 64); err == nil && strings.Trim(v, "0123456789+-.") == "" {
		return importEpoch(seconds, ok)
	}
	if len(v) > 10 && strings.ContainsAny(v[10:11], " t_") {
		v = v[:10] + "T" + v[11:]
	}
	if rest, found := strings.CutSuffix(v, "z"); found {
		v = rest + "Z"
	}
	for _, layout := range []string{time.RFC3339Nano, "2006-01-02T15:04Z07:00", "2006-01-02T15:04:05Z0700", "2006-01-02T15:04Z0700", "2006-01-02T15:04:05", "2006-01-02T15:04", time.DateOnly} {
		if t, err := time.Parse(layout, v); err == nil && t.Year() > 0 {
			_, offset := t.Zone()
			if offset <= -86400 || offset >= 86400 || len(v) > 12 && v[12] == ':' {
				return "", false
			}
			return importStamp(t, strings.Contains(layout, "Z")), true
		}
	}
	return "", false
}

func importEpoch(seconds float64, text bool) (string, bool) {
	// Pydantic splits JSON floats before scaling millisecond timestamps.
	// Numeric strings instead scale the whole value.
	var micros int64
	if !text {
		_, fraction := math.Modf(seconds)
		micros = int64(math.Round(math.Abs(fraction) * 1e6))
		seconds = math.Floor(seconds)
	}
	if math.Abs(seconds) > 20_000_000_000 {
		seconds /= 1000
	}
	if seconds < -62135596800 || seconds >= 253402300800 {
		return "", false
	}
	whole, fraction := math.Modf(seconds)
	return importStamp(time.Unix(int64(whole), (int64(math.Round(fraction*1e6))+micros)*1000).UTC(), true), true
}

func importStamp(t time.Time, aware bool) string {
	out := "2006-01-02T15:04:05"
	if t.Nanosecond()/1000 != 0 {
		out += ".000000"
	}
	if aware {
		out += "Z07:00"
	}
	return t.Format(out)
}

func importBody(c Command, raw []byte) (Command, *apix.Error) {
	decoder := json.NewDecoder(bytes.NewReader(bytes.TrimPrefix(raw, []byte{0xef, 0xbb, 0xbf})))
	decoder.UseNumber()
	var body any
	if decoder.Decode(&body) != nil || body == nil {
		return c, apix.Invalid(apix.Issue{Type: "missing", Loc: []any{"body"}, Msg: "Field required"})
	}
	d, ok := body.(Document)
	if !ok {
		return c, apix.Invalid(apix.Issue{Type: "model_attributes_type", Loc: []any{"body"}, Msg: "Input should be a valid dictionary or object to extract fields from", Input: body})
	}
	return decodeImport(c, d)
}
